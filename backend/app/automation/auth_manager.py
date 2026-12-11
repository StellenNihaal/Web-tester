import base64
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx
from playwright.sync_api import sync_playwright
from sqlalchemy.orm import Session

from app.automation.browser_engine import BrowserEngine
from app.config import settings
from app.models.auth_profile import AuthProfile
from app.models.project import Project
from app.security.credential_vault import decrypt_credentials
from app.security.target_validation import validate_target_url

logger = logging.getLogger(__name__)

_ANTI_BOT_SELECTORS = [
    'iframe[src*="recaptcha"]',
    'iframe[src*="hcaptcha"]',
    'iframe[src*="challenges.cloudflare.com"]',
    'input[autocomplete="one-time-code"]',
]


@dataclass
class AuthExecutionResult:
    success: bool
    message: str
    status_code: int | None = None
    storage_state_path: str | None = None


@dataclass
class BackendAuthBundle:
    headers: dict[str, str]
    query_params: dict[str, str]
    cookies: dict[str, str]


class AuthManager:
    """Manages encrypted frontend & backend authentication without leaking secrets."""

    def __init__(self, db: Session | None = None) -> None:
        self.db = db

    @staticmethod
    def _auth_states_dir() -> Path:
        path = Path(settings.STORAGE_DIR).resolve() / "auth_states"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def get_storage_state_file(self, profile: AuthProfile) -> Path:
        return self._auth_states_dir() / f"project_{profile.project_id}_profile_{profile.id}.json"

    def delete_storage_state(self, profile: AuthProfile) -> None:
        if profile.storage_state_path:
            try:
                state_path = Path(profile.storage_state_path).resolve()
                allowed_root = self._auth_states_dir()
                if state_path.is_relative_to(allowed_root) and state_path.exists():
                    state_path.unlink()
            except Exception:
                logger.warning("Failed to delete storage state for profile %s", profile.id, exc_info=True)

    def authenticate_frontend(
        self,
        profile: AuthProfile,
        project: Project,
        *,
        allow_local: bool = False,
        timeout_ms: int = 15000,
    ) -> AuthExecutionResult:
        """Perform Playwright form login and persist browser storage_state."""
        if profile.module_type != "frontend":
            raise ValueError("Profile is not a frontend authentication profile.")
        if not profile.login_url:
            raise ValueError("Frontend auth profile requires login_url.")

        login_url = validate_target_url(
            profile.login_url,
            allowed_domains=project.allowed_domains,
            allow_local=allow_local,
        )
        creds = decrypt_credentials(profile.encrypted_credentials)

        with BrowserEngine(browser_type="chromium", headless=True, default_timeout_ms=timeout_ms) as engine:
            context = engine.new_context(timeout_ms=timeout_ms)
            page = engine.new_page(context)
            response = page.goto(login_url, wait_until="domcontentloaded", timeout=timeout_ms)
            initial_status = response.status if response else None

            # Refuse to bypass CAPTCHA / OTP / MFA protections
            for selector in _ANTI_BOT_SELECTORS:
                if page.locator(selector).count() > 0:
                    return AuthExecutionResult(
                        success=False,
                        message="Authentication blocked by CAPTCHA or MFA/OTP challenge (automatic bypass is prohibited).",
                        status_code=initial_status,
                    )

            username_sel = creds.get("username_selector", 'input[type="email"], input[name="username"]')
            password_sel = creds.get("password_selector", 'input[type="password"]')
            submit_sel = creds.get("submit_selector", 'button[type="submit"], input[type="submit"]')

            page.locator(username_sel).first.fill(creds["username"])
            page.locator(password_sel).first.fill(creds["password"])
            with page.expect_navigation(wait_until="load", timeout=timeout_ms):
                page.locator(submit_sel).first.click()

            final_url = page.url
            validate_target_url(
                final_url,
                allowed_domains=project.allowed_domains,
                allow_local=allow_local,
            )

            success_pattern = creds.get("success_url_pattern")
            if success_pattern and success_pattern not in final_url:
                return AuthExecutionResult(
                    success=False,
                    message=f"Login did not navigate to expected URL pattern '{success_pattern}'.",
                )

            success_selector = creds.get("success_selector")
            if success_selector and page.locator(success_selector).count() == 0:
                return AuthExecutionResult(
                    success=False,
                    message=f"Expected post-login selector '{success_selector}' was not found.",
                )

            state_file = self.get_storage_state_file(profile)
            context.storage_state(path=str(state_file))

            if self.db is not None:
                profile.storage_state_path = str(state_file)
                self.db.commit()
                self.db.refresh(profile)

            return AuthExecutionResult(
                success=True,
                message="Frontend login succeeded and browser authentication state was saved.",
                status_code=200,
                storage_state_path=str(state_file),
            )

    def build_backend_auth_bundle(
        self,
        profile: AuthProfile,
        project: Project,
        *,
        allow_local: bool = False,
    ) -> BackendAuthBundle:
        """Decrypt backend credentials in memory and build HTTP auth headers/params/cookies."""
        if profile.module_type != "backend":
            raise ValueError("Profile is not a backend authentication profile.")

        creds = decrypt_credentials(profile.encrypted_credentials)
        auth_type = profile.auth_type
        headers: dict[str, str] = {}
        query_params: dict[str, str] = {}
        cookies: dict[str, str] = {}

        if auth_type == "bearer":
            prefix = creds.get("prefix", "Bearer").strip()
            headers["Authorization"] = f"{prefix} {creds['token']}"
        elif auth_type == "basic":
            raw = f"{creds['username']}:{creds['password']}".encode("utf-8")
            encoded = base64.b64encode(raw).decode("ascii")
            headers["Authorization"] = f"Basic {encoded}"
        elif auth_type == "api_key":
            key_name = creds["key_name"]
            api_key = creds["api_key"]
            if creds.get("location", "header") == "query":
                query_params[key_name] = api_key
            else:
                headers[key_name] = api_key
        elif auth_type == "oauth2":
            token_url = validate_target_url(
                creds["token_url"],
                allowed_domains=project.allowed_domains,
                allow_local=allow_local,
            )
            form_data: dict[str, Any] = {
                "grant_type": creds.get("grant_type", "client_credentials"),
                "client_id": creds["client_id"],
                "client_secret": creds["client_secret"],
            }
            if creds.get("scope"):
                form_data["scope"] = creds["scope"]
            if form_data["grant_type"] == "password":
                form_data["username"] = creds.get("username", "")
                form_data["password"] = creds.get("password", "")

            with httpx.Client(timeout=15.0, follow_redirects=False) as client:
                resp = client.post(token_url, data=form_data)
                resp.raise_for_status()
                token_payload = resp.json()
            access_token = token_payload.get("access_token")
            if not access_token:
                raise ValueError("OAuth2 token endpoint did not return 'access_token'.")
            headers["Authorization"] = f"Bearer {access_token}"
        elif auth_type == "cookie":
            cookies = dict(creds.get("cookies") or {})
            if cookies:
                headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
        elif auth_type == "custom_headers":
            headers = dict(creds.get("headers") or {})
        else:
            raise ValueError(f"Unsupported backend auth_type '{auth_type}'.")

        return BackendAuthBundle(headers=headers, query_params=query_params, cookies=cookies)

    def test_backend_auth(
        self,
        profile: AuthProfile,
        project: Project,
        *,
        test_url: str | None = None,
        allow_local: bool = False,
    ) -> AuthExecutionResult:
        """Verify backend authentication against an authorized endpoint using Playwright APIRequestContext."""
        target = validate_target_url(
            test_url or project.api_base_url or project.base_url,
            allowed_domains=project.allowed_domains,
            allow_local=allow_local,
        )
        bundle = self.build_backend_auth_bundle(profile, project, allow_local=allow_local)

        if bundle.query_params:
            sep = "&" if "?" in target else "?"
            target = f"{target}{sep}{urlencode(bundle.query_params)}"

        with sync_playwright() as p:
            req_ctx = p.request.new_context(extra_http_headers=bundle.headers)
            try:
                response = req_ctx.get(target, timeout=15000, max_redirects=0)
                status_code = response.status
            finally:
                req_ctx.dispose()

        if status_code in (401, 403):
            return AuthExecutionResult(
                success=False,
                message=f"Authentication rejected with HTTP {status_code}.",
                status_code=status_code,
            )
        if status_code >= 400:
            return AuthExecutionResult(
                success=False,
                message=f"Target returned HTTP {status_code} during auth verification.",
                status_code=status_code,
            )

        return AuthExecutionResult(
            success=True,
            message=f"Backend authentication ({profile.auth_type}) verified with HTTP {status_code}.",
            status_code=status_code,
        )
