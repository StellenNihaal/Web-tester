import base64
import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse

import httpx
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page, Route, sync_playwright
from sqlalchemy.orm import Session

from app.automation import login_form
from app.automation.browser_engine import BrowserEngine
from app.automation.page_readiness import wait_until_interactive
from app.config import settings
from app.models.auth_profile import AuthProfile
from app.models.execution import TestRun
from app.models.project import Project
from app.security.credential_vault import decrypt_credentials, encrypt_credentials
from app.security.target_validation import validate_target_url

logger = logging.getLogger(__name__)

_ANTI_BOT_SELECTORS = [
    'iframe[src*="recaptcha"]',
    'iframe[src*="hcaptcha"]',
    'iframe[src*="challenges.cloudflare.com"]',
    'input[autocomplete="one-time-code"]',
]

_CHALLENGE_MESSAGE = (
    "Authentication blocked by CAPTCHA or MFA/OTP challenge (automatic bypass is prohibited). "
    "Use 'Open Live Browser' next to the saved login to do this step yourself."
)

EMAIL_NOT_CONFIRMED = "The site asks to confirm the account's email address before it can be used."
_VERIFY_EMAIL_RE = re.compile(
    r"(verify|confirm|activate)[^.]{0,30}(e-?mail|account)|check your (e-?mail|inbox)"
    r"|(sent|send)[^.]{0,40}(verification|confirmation|activation)",
    re.IGNORECASE,
)

# Error text the page shows; `status` and `polite` regions are where toast libraries put it.
_VISIBLE_ERRORS_JS = """() => {
    const visible = (el) => {
        const s = getComputedStyle(el);
        return s.display !== 'none' && s.visibility !== 'hidden' && el.getClientRects().length > 0;
    };
    const selector = '[role="alert"], [role="status"], [aria-live], .error, .error-message, .field-error, '
        + '.invalid-feedback, .alert-danger, .validation-error, [data-sonner-toast]';
    const seen = new Set();
    document.querySelectorAll(selector).forEach((el) => {
        const text = visible(el) ? (el.innerText || '').trim().replace(/\\s+/g, ' ') : '';
        if (text) seen.add(text.slice(0, 200));
    });
    return Array.from(seen).slice(0, 3);
}"""

# Sites without any of those marks still show the reason in red. Only read once a login has failed:
# a page may also have red text that is always there.
_RED_TEXT_JS = """() => {
    const isRed = (el) => {
        if (/(^|\\s)text-(red-\\d+|danger|error|destructive)(\\s|$)/.test(el.getAttribute('class') || '')) return true;
        const rgb = getComputedStyle(el).color.match(/^rgba?\\((\\d+), (\\d+), (\\d+)/);
        return !!rgb && +rgb[1] >= 150 && +rgb[2] <= 90 && +rgb[3] <= 90;
    };
    const seen = new Set();
    document.querySelectorAll('p, span, div, li, small, strong').forEach((el) => {
        if (el.closest('a, button, label') || el.querySelector('input, button, p, div, li')) return;
        if (!el.getClientRects().length || getComputedStyle(el).visibility === 'hidden') return;
        const text = (el.innerText || '').trim().replace(/\\s+/g, ' ');
        if (text.length >= 8 && isRed(el)) seen.add(text.slice(0, 200));
    });
    return Array.from(seen).slice(0, 3);
}"""


def has_auth_challenge(page: Page) -> bool:
    """Whether the page asks for a CAPTCHA or one-time code, which must never be solved automatically."""
    return any(page.locator(selector).count() > 0 for selector in _ANTI_BOT_SELECTORS)


def password_field_visible(page: Page) -> bool:
    return page.locator('input[type="password"]:visible').count() > 0


def asks_to_verify_email(page: Page) -> bool:
    """Whether the page only tells the user to open an email first.

    A signed-in page may carry the same words in a banner, so only a page with little else on it counts.
    """
    text = page.evaluate("() => (document.body && document.body.innerText || '').trim()")
    return len(text) < 1200 and bool(_VERIFY_EMAIL_RE.search(text))


def visible_errors(page: Page, secrets: tuple[str, ...] = (), *, red_text: bool = False) -> str:
    """The error text a user would see, without any credential the page echoes back."""
    try:
        text = "; ".join(page.evaluate(_RED_TEXT_JS if red_text else _VISIBLE_ERRORS_JS))
    except PlaywrightError:  # the page is navigating
        return ""
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[REDACTED]")
    return text


@dataclass
class AuthExecutionResult:
    success: bool
    message: str
    status_code: int | None = None
    storage_state_path: str | None = None
    landing_url: str | None = None


@dataclass
class BackendAuthBundle:
    headers: dict[str, str]
    query_params: dict[str, str]
    cookies: dict[str, str]
    # Values for the {{AUTH_*}} references that build_ai_safe_auth_summary and the prompts offer.
    secrets: dict[str, str] = field(default_factory=dict, repr=False)


def find_project_profile(db: Session, project_id: int) -> AuthProfile | None:
    """The login to use when none was chosen: the newest active one."""
    return (
        db.query(AuthProfile)
        .filter(
            AuthProfile.project_id == project_id,
            AuthProfile.module_type == "frontend",
            AuthProfile.auth_type == "form_login",
            AuthProfile.is_active.is_(True),
        )
        .order_by(AuthProfile.id.desc())
        .first()
    )


def backend_profile_id(db: Session, project_id: int) -> int | None:
    """The API login to use when none was chosen: the newest active one."""
    return (
        db.query(AuthProfile.id)
        .filter(AuthProfile.project_id == project_id, AuthProfile.module_type == "backend", AuthProfile.is_active.is_(True))
        .order_by(AuthProfile.id.desc())
        .limit(1)
        .scalar()
    )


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

    def release_profile(self, profile: AuthProfile) -> None:
        """Make a profile deletable: past runs forget which login they used, and its saved session is removed."""
        assert self.db is not None
        self.db.query(TestRun).filter(TestRun.auth_profile_id == profile.id).update(
            {TestRun.auth_profile_id: None}, synchronize_session=False
        )
        self.delete_storage_state(profile)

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
        if not creds.get("password"):
            if self.session_works(profile, project, allow_local=allow_local):
                return AuthExecutionResult(True, "The saved login still works.", storage_state_path=profile.storage_state_path)
            return AuthExecutionResult(
                False, "This login was made in the live browser, so no password is saved, and it does not work any more. Log in there again."
            )

        try:
            with BrowserEngine(browser_type="chromium", headless=True, default_timeout_ms=timeout_ms) as engine:
                context = engine.new_context(timeout_ms=timeout_ms)
                page = engine.new_page(context)
                response = page.goto(login_url, wait_until="domcontentloaded", timeout=timeout_ms)
                if has_auth_challenge(page):
                    return AuthExecutionResult(
                        success=False,
                        message=_CHALLENGE_MESSAGE,
                        status_code=response.status if response else None,
                    )
                failure = self._fill_in_and_wait(page, creds, timeout_ms)
                validate_target_url(
                    page.url,
                    allowed_domains=project.allowed_domains,
                    allow_local=allow_local,
                )
                if failure is not None:
                    return AuthExecutionResult(success=False, message=failure)
                landing_url = urlparse(page.url)._replace(query="").geturl()  # a query may carry a login token
                state_file = self.save_storage_state(profile, context, landing_url)
        except PlaywrightError as exc:
            # Playwright's message can quote the value being typed, so only the kind of error is reported.
            logger.warning("Login for auth profile %s could not be completed: %s", profile.id, type(exc).__name__)
            return AuthExecutionResult(
                success=False,
                message=(
                    "The login form could not be completed: the page did not load in time, or the username, "
                    "password or submit button was not found."
                ),
            )

        return AuthExecutionResult(
            success=True,
            message="Frontend login succeeded and browser authentication state was saved.",
            status_code=200,
            storage_state_path=str(state_file),
            landing_url=landing_url,
        )

    def ensure_frontend_session(
        self,
        profile: AuthProfile,
        project: Project,
        *,
        allow_local: bool = False,
        timeout_ms: int = 15000,
    ) -> AuthExecutionResult:
        """Reuse the saved browser session if the site still accepts it; otherwise log in again."""
        landing_url = decrypt_credentials(profile.encrypted_credentials).get("landing_url")
        if self._session_still_works(profile.storage_state_path, landing_url, project, allow_local, timeout_ms):
            return AuthExecutionResult(
                success=True,
                message="The saved login is still valid.",
                storage_state_path=profile.storage_state_path,
                landing_url=landing_url,
            )
        result = self.authenticate_frontend(profile, project, allow_local=allow_local, timeout_ms=timeout_ms)
        if result.success and not self._session_still_works(
            result.storage_state_path, result.landing_url, project, allow_local, timeout_ms
        ):
            return AuthExecutionResult(
                success=False,
                message="The login worked, but the site forgets it in a new browser window, so it cannot be reused.",
            )
        return result

    def session_works(self, profile: AuthProfile, project: Project, *, allow_local: bool = False) -> bool:
        """Whether the site still accepts the saved session."""
        landing_url = decrypt_credentials(profile.encrypted_credentials).get("landing_url")
        return self._session_still_works(profile.storage_state_path, landing_url, project, allow_local, 15000)

    def forget_session(self, profile: AuthProfile) -> None:
        assert self.db is not None
        self.delete_storage_state(profile)
        profile.storage_state_path = None
        self.db.commit()

    @staticmethod
    def _session_still_works(
        state_path: str | None,
        landing_url: str | None,
        project: Project,
        allow_local: bool,
        timeout_ms: int,
    ) -> bool:
        """Open the page the login ended on and see whether the site still shows it."""
        if not landing_url or not state_path or not Path(state_path).exists():
            return False
        target = validate_target_url(landing_url, allowed_domains=project.allowed_domains, allow_local=allow_local)
        try:
            with BrowserEngine(browser_type="chromium", headless=True, default_timeout_ms=timeout_ms) as engine:
                page = engine.new_page(engine.new_context(storage_state=state_path, timeout_ms=timeout_ms))
                response = page.goto(target, wait_until="load", timeout=timeout_ms)
                page.wait_for_timeout(1500)  # single-page apps decide after loading whether to show the login
                if response is not None and response.status >= 400:
                    return False
                return urlparse(page.url).path.rstrip("/") == urlparse(target).path.rstrip("/") and not (
                    password_field_visible(page)
                )
        except PlaywrightError:
            return False

    def save_storage_state(self, profile: AuthProfile, context: Any, landing_url: str) -> Path:
        """Keep the signed-in browser session, and the page it starts on, for crawls and tests."""
        # indexed_db: some sites (Firebase) keep their login there instead of in cookies.
        return self.store_session(profile, context.storage_state(indexed_db=True), landing_url)

    def store_session(self, profile: AuthProfile, state: Any, landing_url: str) -> Path:
        state_file = self.get_storage_state_file(profile)
        state_file.write_text(json.dumps(state), encoding="utf-8")
        if self.db is not None:
            profile.storage_state_path = str(state_file)
            profile.encrypted_credentials = encrypt_credentials(
                {**decrypt_credentials(profile.encrypted_credentials), "landing_url": landing_url}
            )
            self.db.commit()
            self.db.refresh(profile)
        return state_file

    @classmethod
    def _fill_in_and_wait(cls, page: Page, creds: dict[str, Any], timeout_ms: int) -> str | None:
        """Submit the login form once the page is ready for it. Returns the reason if the login failed, else None."""
        password = str(creds["password"])
        stopped: list[bool] = []

        def stop(route: Route) -> None:
            stopped.append(True)
            route.abort("aborted")  # the browser stays on the login page

        # A form whose code is not running yet sends the password in the address. That never leaves the browser.
        page.route(lambda url: any(value == password for _, value in parse_qsl(urlparse(url).query)), stop)
        try:
            page.wait_for_load_state("load", timeout=timeout_ms)
        except PlaywrightError:  # a slow image or tracker must not prevent the login
            pass
        wait_until_interactive(page, timeout_ms)
        for pause_ms in (1000, 3000, 0):
            stopped.clear()
            cls._submit_login_form(page, creds, timeout_ms)
            page.wait_for_timeout(300)
            if not stopped:
                return cls._await_login(page, creds, timeout_ms)
            page.wait_for_timeout(pause_ms)
        return "The login page did not become ready: its form would have put the password in the page address."

    @staticmethod
    def _submit_login_form(page: Page, creds: dict[str, Any], timeout_ms: int) -> None:
        username = login_form.find_username(page, creds.get("username_selector"), timeout_ms)
        username.fill(creds["username"], timeout=timeout_ms)
        submit_selector = creds.get("submit_selector")
        password = login_form.find_password(page, creds.get("password_selector"))
        if password is None:
            # Some sites ask for the password on a second step.
            login_form.submit(page, username, submit_selector, timeout_ms)
            page.locator(login_form.DEFAULT_PASSWORD).filter(visible=True).first.wait_for(timeout=timeout_ms)
            password = login_form.find_password(page, creds.get("password_selector"))
            assert password is not None
        password.fill(creds["password"], timeout=timeout_ms)
        login_form.submit(page, password, submit_selector, timeout_ms)

    @staticmethod
    def _await_login(page: Page, creds: dict[str, Any], timeout_ms: int) -> str | None:
        """Wait until the login clearly worked. Returns the reason if it did not, else None.

        Single-page apps sign in without a page load, so this watches the page instead of waiting for one.
        """
        pattern = creds.get("success_url_pattern")
        success_selector = creds.get("success_selector")
        secrets = (str(creds["password"]), str(creds["username"]))
        deadline = time.monotonic() + timeout_ms / 1000
        signed_in_since: float | None = None
        errors = ""
        error_since: float | None = None
        while time.monotonic() < deadline:
            page.wait_for_timeout(250)
            now = time.monotonic()
            try:
                if has_auth_challenge(page):
                    return _CHALLENGE_MESSAGE
                still_asking = password_field_visible(page)
                if pattern or success_selector:
                    reached = (not pattern or pattern in page.url) and (
                        not success_selector or page.locator(success_selector).count() > 0
                    )
                else:
                    reached = not still_asking
            except PlaywrightError:  # the page is navigating
                signed_in_since = None
                continue
            if reached:
                signed_in_since = signed_in_since or now
                # A form can disappear for a moment while the site is still checking the password.
                if now - signed_in_since >= 1.0:
                    page.wait_for_load_state("load", timeout=timeout_ms)
                    return EMAIL_NOT_CONFIRMED if asks_to_verify_email(page) else None
                continue
            signed_in_since = None
            errors = visible_errors(page, secrets) if still_asking else ""
            error_since = (error_since or now) if errors else None
            if error_since and now - error_since >= 2.0:
                break

        if not errors and password_field_visible(page):
            errors = visible_errors(page, secrets, red_text=True)
        if errors:
            return f"The site refused the login: {errors}"
        if pattern and pattern not in page.url:
            return f"Login did not navigate to expected URL pattern '{pattern}'."
        if success_selector:
            return f"Expected post-login selector '{success_selector}' was not found."
        return "The site kept showing the login form after the credentials were submitted."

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
        secrets: dict[str, str] = {}

        if auth_type == "bearer":
            prefix = creds.get("prefix", "Bearer").strip()
            headers["Authorization"] = f"{prefix} {creds['token']}"
            secrets["AUTH_BEARER_TOKEN"] = creds["token"]
        elif auth_type == "basic":
            raw = f"{creds['username']}:{creds['password']}".encode("utf-8")
            encoded = base64.b64encode(raw).decode("ascii")
            headers["Authorization"] = f"Basic {encoded}"
            secrets.update(AUTH_USERNAME=creds["username"], AUTH_PASSWORD=creds["password"])
        elif auth_type == "api_key":
            key_name = creds["key_name"]
            api_key = creds["api_key"]
            secrets["AUTH_API_KEY"] = api_key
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
            secrets["AUTH_OAUTH2_TOKEN"] = access_token
        elif auth_type == "cookie":
            cookies = dict(creds.get("cookies") or {})
            if cookies:
                headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
                secrets["AUTH_COOKIES"] = headers["Cookie"]
        elif auth_type == "custom_headers":
            headers = dict(creds.get("headers") or {})
        else:
            raise ValueError(f"Unsupported backend auth_type '{auth_type}'.")

        if "Authorization" in headers:
            secrets["AUTH_HEADER"] = headers["Authorization"]
        return BackendAuthBundle(
            headers=headers, query_params=query_params, cookies=cookies,
            secrets={k: str(v) for k, v in secrets.items()},
        )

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
