"""Logging in by hand: a person uses a visible browser window, and the finished session is kept.

For sites with a CAPTCHA or a one-time code. The program opens the login page, types the saved username and
password, and watches. It never clicks, answers or works around the challenge.
"""
import json
import logging
import threading
import time
from typing import Any
from urllib.parse import urlparse

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import BrowserContext, Page

from app.automation import login_form
from app.automation.auth_manager import (
    AuthExecutionResult,
    AuthManager,
    has_auth_challenge,
    password_field_visible,
)
from app.automation.browser_engine import BrowserEngine
from app.automation.page_readiness import wait_until_interactive
from app.models.auth_profile import AuthProfile
from app.models.project import Project
from app.security.credential_vault import decrypt_credentials
from app.security.target_validation import is_domain_allowed, validate_target_url

logger = logging.getLogger(__name__)

TIME_LIMIT_S = 240  # browsers give up on an unanswered request after 300 seconds
_HEADLESS = False
_one_window = threading.Lock()


def log_in_by_hand(
    manager: AuthManager, profile: AuthProfile, project: Project, *, allow_local: bool = False
) -> AuthExecutionResult:
    """Open the login page in a window on this computer and keep the session once the person closes it."""
    if not profile.login_url:
        raise ValueError("Frontend auth profile requires login_url.")
    login_url = validate_target_url(
        profile.login_url, allowed_domains=project.allowed_domains, allow_local=allow_local
    )
    if not _one_window.acquire(blocking=False):
        return AuthExecutionResult(False, "A login window is already open. Finish or close that one first.")
    try:
        with BrowserEngine(browser_type="chromium", headless=_HEADLESS) as engine:
            context = engine.new_context()
            page = engine.new_page(context)
            page.goto(login_url, wait_until="domcontentloaded")
            wait_until_interactive(page)
            _type_login(page, decrypt_credentials(profile.encrypted_credentials))
            session = _watch(context, login_url, project)
    except PlaywrightError as exc:
        logger.warning("Manual login for auth profile %s stopped: %s", profile.id, type(exc).__name__)
        return AuthExecutionResult(
            False, "The login window could not be used. It opens on the computer that runs the API, which needs a screen."
        )
    finally:
        _one_window.release()

    if session is None:
        return AuthExecutionResult(
            False, "No finished login was seen. Log in, wait until the site shows your account, then close the window."
        )
    state, landing_url = session
    manager.store_session(profile, state, landing_url)
    if not manager.session_works(profile, project, allow_local=allow_local):
        manager.forget_session(profile)
        return AuthExecutionResult(
            False, "The site did not accept the login in a new window. Log in again and close the window only when you "
            "see your account.",
        )
    return AuthExecutionResult(
        True, "Login saved. Crawls and tests use it until the site signs it out.", storage_state_path=profile.storage_state_path
    )


def _type_login(page: Page, creds: dict[str, Any]) -> None:
    """Fill in what is already known; the person does the rest."""
    try:
        login_form.find_username(page, creds.get("username_selector"), 5000).fill(creds["username"], timeout=3000)
        password = login_form.find_password(page, creds.get("password_selector"))
        if password is not None:
            password.fill(creds["password"], timeout=3000)
    except PlaywrightError:
        pass


def _pause(page: Page) -> None:
    page.wait_for_timeout(500)


def _watch(context: BrowserContext, login_url: str, project: Project) -> tuple[dict[str, Any], str] | None:
    """Remember the session of the last signed-in page until the window is closed or the time is up."""
    deadline = time.monotonic() + TIME_LIMIT_S
    session: tuple[dict[str, Any], str] | None = None
    seen_password = False
    last_key, last_time = "", 0.0
    while time.monotonic() < deadline and context.pages:
        try:
            _pause(context.pages[-1])
            pages = [
                p for p in context.pages if is_domain_allowed(urlparse(p.url).hostname or "", project.allowed_domains)
            ]
            if not pages:
                continue  # for example on the page of a "Log in with ..." provider
            page = pages[-1]
            if password_field_visible(page):
                seen_password = True
                continue
            if has_auth_challenge(page):
                continue
            url = urlparse(page.url)._replace(query="").geturl()  # a query may carry a login token
            if urlparse(url).path == urlparse(login_url).path and not seen_password:
                continue  # the login has not started yet
            key = url + json.dumps(context.cookies(), sort_keys=True)
            if key == last_key and time.monotonic() - last_time < 5:
                continue
            session = (_own_session(context.storage_state(indexed_db=True), project), url)
            last_key, last_time = key, time.monotonic()
        except PlaywrightError:  # the page is navigating, or the window was just closed
            continue
    return session


def _own_session(state: Any, project: Project) -> dict[str, Any]:
    """Only what belongs to the tested site: a Google or Microsoft login used on the way is not kept."""
    sites = {".".join(domain.lower().strip(".").split(".")[-2:]) for domain in project.allowed_domains}

    def own(host: str) -> bool:
        return ".".join(host.lower().strip(".").split(".")[-2:]) in sites

    return {
        "cookies": [c for c in state.get("cookies", []) if own(c.get("domain", ""))],
        "origins": [o for o in state.get("origins", []) if own(urlparse(o.get("origin", "")).hostname or "")],
    }
