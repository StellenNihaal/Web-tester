"""Gets a crawl signed in: reuses a saved login, or creates one test account, or explains why neither is possible."""
import logging
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urljoin, urlparse

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Locator, Page
from sqlalchemy.orm import Session

from app.automation.auth_manager import (
    EMAIL_NOT_CONFIRMED,
    AuthManager,
    asks_to_verify_email,
    find_project_profile,
    has_auth_challenge,
    password_field_visible,
    visible_errors,
)
from app.automation.browser_engine import BrowserEngine
from app.automation.page_readiness import wait_until_interactive
from app.models.auth_profile import AuthProfile
from app.models.project import Project
from app.schemas.auto_signup import SignupFieldSchema
from app.security.access_control import record_audit_event
from app.security.credential_vault import encrypt_credentials
from app.security.target_validation import TargetValidationError, is_domain_allowed, validate_target_url
from app.services.auto_signup_data_generator import AutoSignupDataGenerator
from app.services.auto_signup_executor import (
    _DUPLICATE_ACCOUNT_PATTERNS,
    _best_css_or_locator,
    _detect_live_captcha_or_otp,
)
from app.services.website_analyzer import discover_signup_form

logger = logging.getLogger(__name__)

AuthStatus = Literal[
    "signed_in",  # with a saved login
    "signed_up",  # an account was created and works
    "verification_required",  # the account exists, but a person has to open an email first
    "login_failed",
    "signup_failed",
    "skipped",  # signing up is possible but not configured or not confirmed
    "not_available",  # the site offers nothing to sign in with
]

_SIGNUP_RE = re.compile(
    r"sign[\s_-]?up|\bregister\b|registration|create[\s_-]+(an[\s_-]+|your[\s_-]+|a[\s_-]+|new[\s_-]+|free[\s_-]+)*account|\bjoin\b",
    re.I,
)
_LOGIN_RE = re.compile(r"log[\s_-]?in|sign[\s_-]?in", re.I)
_MAYBE_SIGNUP_RE = re.compile(r"get[\s_-]?started|free[\s_-]?trial|start[\s_-]?free", re.I)
_STEP_BUTTON_RE = re.compile(rf"{_SIGNUP_RE.pattern}|next|continue|submit|get started", re.I)
_COMMON_SIGNUP_PATHS = ("/signup", "/register", "/sign-up")
_COMMON_LOGIN_PATHS = ("/login", "/signin", "/sign-in")
_MAX_CANDIDATES = 5
_MAX_SIGNUP_STEPS = 5
_CORE_FIELDS = frozenset(
    {"email", "username", "password", "confirm_password", "name", "first_name", "last_name", "terms_and_conditions"}
)
_MARKETING_RE = re.compile(r"newsletter|marketing|promotion|offers|updates", re.I)
_TERMS_RE = re.compile(r"terms|conditions|privacy|policy|agree|consent", re.I)
_CREATED_RE = re.compile(r"account (has been |was )?created|\bsuccess|registration complete", re.I)

# A field people cannot see or reach is a trap for bots, or is filled by the site itself.
_IS_TRAP_JS = """(el) => {
    const r = el.getBoundingClientRect();
    const offScreen = r.right + scrollX <= 0 || r.bottom + scrollY <= 0;
    return offScreen || r.width < 3 || r.height < 3 || el.tabIndex < 0 || !!el.closest('[aria-hidden="true"]');
}"""
_LINKS_JS = """() => Array.from(document.querySelectorAll('a[href]')).map((a) => [
    a.href, (a.innerText || a.getAttribute('aria-label') || '').trim().slice(0, 80)])"""
_CHECKBOX_LABEL_JS = """(el) => [el.name, el.id, ...Array.from(el.labels || []).map((l) => l.innerText)].join(' ')"""


@dataclass
class AuthOutcome:
    status: AuthStatus
    message: str
    auth_profile_id: int | None = None
    landing_url: str | None = None

    @property
    def authenticated(self) -> bool:
        return self.status in ("signed_in", "signed_up")

    def to_dict(self) -> dict[str, Any]:
        return {"status": self.status, "message": self.message, "auth_profile_id": self.auth_profile_id}


@dataclass
class _AuthPages:
    signup_url: str | None = None
    login_url: str | None = None


@dataclass
class _SignupAttempt:
    page: Page
    email: str
    password: str
    tag: str
    username: str | None = None
    used_email: bool = False
    used_password: bool = False
    rejected_status: int | None = None
    mentioned_email_check: bool = False  # the form said so before it was sent
    needs_verification: bool = False
    seen_fields: set[str] = field(default_factory=set)


class AuthPreparationService:
    def __init__(self, db: Session, *, allow_local: bool = False, timeout_ms: int = 15000) -> None:
        self.db = db
        self.allow_local = allow_local
        self.timeout_ms = timeout_ms
        self.manager = AuthManager(db)

    def prepare(
        self,
        project: Project,
        *,
        start_url: str | None = None,
        auth_profile_id: int | None = None,
        confirm_production_signup: bool = False,
        user_id: int | None = None,
        progress_cb: Callable[[int, str], None] | None = None,
    ) -> AuthOutcome:
        """Sign in if that is possible and allowed. A site that cannot be signed in to is reported, not raised."""
        report = progress_cb or (lambda pct, step: None)
        profile = self._select_profile(project, auth_profile_id)
        try:
            if profile is not None:
                report(6, "Logging in with the saved account")
                return self._log_in(profile, project, "signed_in")
            report(6, "Looking for login and sign-up pages")
            pages = self._find_auth_pages(project, start_url or project.base_url)
            blocked = self._why_not_sign_up(project, pages, confirm_production_signup)
            if blocked is not None:
                return blocked
            report(8, "Creating a test account")
            return self._sign_up(project, pages, user_id)
        except TargetValidationError as exc:
            return AuthOutcome("login_failed", f"Signing in led to a page that is not allowed: {exc}")
        except PlaywrightError as exc:
            logger.warning("Auth preparation failed for project %s: %s", project.id, type(exc).__name__)
            return AuthOutcome("login_failed", "The login or sign-up page did not respond in time.")

    def _select_profile(self, project: Project, auth_profile_id: int | None) -> AuthProfile | None:
        if auth_profile_id is None:
            return find_project_profile(self.db, project.id)
        profile = (
            self.db.query(AuthProfile)
            .filter(
                AuthProfile.id == auth_profile_id,
                AuthProfile.project_id == project.id,
                AuthProfile.module_type == "frontend",
            )
            .first()
        )
        if profile is None:
            raise ValueError(f"Frontend auth profile {auth_profile_id} not found in project {project.id}.")
        return profile

    def _log_in(self, profile: AuthProfile, project: Project, success: AuthStatus) -> AuthOutcome:
        result = self.manager.ensure_frontend_session(
            profile, project, allow_local=self.allow_local, timeout_ms=self.timeout_ms
        )
        if result.success:
            return AuthOutcome(success, f"Signed in with '{profile.name}'.", profile.id, result.landing_url)
        if result.message == EMAIL_NOT_CONFIRMED:
            return self._needs_verification(profile)
        return AuthOutcome("login_failed", f"Login with '{profile.name}' failed. {result.message}", profile.id)

    @staticmethod
    def _needs_verification(profile: AuthProfile) -> AuthOutcome:
        return AuthOutcome(
            "verification_required",
            "The test account exists, but the site sent a confirmation email. Open it in the account's inbox, "
            "then start the crawl again: the same account will be used.",
            profile.id,
        )

    @staticmethod
    def _why_not_sign_up(project: Project, pages: _AuthPages, confirmed: bool) -> AuthOutcome | None:
        if pages.signup_url is None:
            if pages.login_url is None:
                return AuthOutcome("not_available", "No login or sign-up page was found.")
            return AuthOutcome(
                "not_available",
                "The site has a login but no sign-up form that can be filled in. Add a login under the project's "
                "authentication profiles to test the pages behind it.",
            )
        if not project.signup_email:
            return AuthOutcome(
                "skipped",
                "The site has a sign-up form. To let it create a test account, set a test inbox under Settings > Authentication Profiles.",
            )
        if project.environment_type == "production" and not confirmed:
            return AuthOutcome(
                "skipped", "Creating a test account on a production site was not confirmed for this crawl."
            )
        return None

    # --- Finding the pages ---

    def _allowed(self, url: str, project: Project) -> bool:
        return is_domain_allowed((urlparse(url).hostname or "").lower(), project.allowed_domains)

    def _open(self, page: Page, url: str, project: Project) -> bool:
        """Open an allowed page; False if it is missing or leads somewhere that is not allowed."""
        try:
            target = validate_target_url(url, allowed_domains=project.allowed_domains, allow_local=self.allow_local)
            response = page.goto(target, wait_until="load", timeout=self.timeout_ms)
            validate_target_url(page.url, allowed_domains=project.allowed_domains, allow_local=self.allow_local)
        except (PlaywrightError, TargetValidationError):
            return False
        if response is not None and response.status >= 400:
            return False
        try:
            page.locator("input:visible, a[href]:visible, button:visible").first.wait_for(timeout=3000)
        except PlaywrightError:
            pass
        wait_until_interactive(page)
        return True

    def _find_auth_pages(self, project: Project, start_url: str) -> _AuthPages:
        found = _AuthPages()
        with BrowserEngine(browser_type="chromium", headless=True, default_timeout_ms=self.timeout_ms) as engine:
            page = engine.new_page(engine.new_context(timeout_ms=self.timeout_ms))
            if not self._open(page, start_url, project):
                raise PlaywrightError("The start page did not open.")
            self._classify(page, found)
            links = self._auth_links(page, project)
            root = f"{urlparse(page.url).scheme}://{urlparse(page.url).netloc}"
            visited = {page.url}

            def visit(candidates: list[str], wanted: str) -> None:
                for url in candidates:
                    if getattr(found, wanted) is not None:
                        return
                    if url in visited:
                        continue
                    visited.add(url)
                    if not self._open(page, url, project):
                        continue
                    self._classify(page, found)
                    # A login page usually links to the sign-up page, and the other way round.
                    for kind, more in self._auth_links(page, project).items():
                        links[kind].extend(u for u in more if u not in links[kind])

            visit(links["login_url"][:_MAX_CANDIDATES], "login_url")
            visit(links["signup_url"][:_MAX_CANDIDATES], "signup_url")
            visit([urljoin(root, path) for path in _COMMON_LOGIN_PATHS], "login_url")
            visit(links["signup_url"][:_MAX_CANDIDATES], "signup_url")
            visit([urljoin(root, path) for path in _COMMON_SIGNUP_PATHS], "signup_url")
        return found

    def _auth_links(self, page: Page, project: Project) -> dict[str, list[str]]:
        signup: list[str] = []
        maybe: list[str] = []
        login: list[str] = []
        for href, text in page.evaluate(_LINKS_JS):
            if not href.startswith("http") or not self._allowed(href, project):
                continue
            label = f"{urlparse(href).path} {text}"
            if _SIGNUP_RE.search(label):
                signup.append(href)
            elif _LOGIN_RE.search(label):
                login.append(href)
            elif _MAYBE_SIGNUP_RE.search(label):
                maybe.append(href)
        return {"signup_url": list(dict.fromkeys(signup + maybe)), "login_url": list(dict.fromkeys(login))}

    @staticmethod
    def _classify(page: Page, found: _AuthPages) -> None:
        """Record what the open page is, going by the form on it and not by its address alone."""
        signup_address = bool(_SIGNUP_RE.search(urlparse(page.url).path))
        if not password_field_visible(page) and not signup_address:
            return
        form = discover_signup_form(page, max_steps=1, probe_dynamic=False)
        kinds = {f.semantic_type for f in form.fields if f.visible and f.field_type != "hidden"}
        if "password" not in kinds:
            # The first step of a longer sign-up may ask for the email address only.
            if signup_address and "email" in kinds:
                found.signup_url = found.signup_url or page.url
            return
        button = str((form.submit_button or {}).get("text") or "")
        is_signup = (
            "confirm_password" in kinds
            or bool(_SIGNUP_RE.search(button))
            or (not _LOGIN_RE.search(button) and (signup_address or bool({"name", "first_name"} & kinds)))
        )
        if is_signup:
            found.signup_url = found.signup_url or page.url
        else:
            found.login_url = found.login_url or page.url

    # --- Creating the account ---

    def _sign_up(self, project: Project, pages: _AuthPages, user_id: int | None) -> AuthOutcome:
        assert pages.signup_url and project.signup_email
        password = f"Qa7!{secrets.token_urlsafe(9)}"
        with BrowserEngine(browser_type="chromium", headless=True, default_timeout_ms=self.timeout_ms) as engine:
            context = engine.new_context(timeout_ms=self.timeout_ms)
            page = engine.new_page(context)
            if not self._open(page, pages.signup_url, project):
                return AuthOutcome("signup_failed", "The sign-up page could not be opened.")

            # Saved before anything is sent: if the worker stops half-way, the next crawl finds this login
            # and does not create a second account.
            profile = self._save_profile(project, pages, password, user_id)
            if profile is None:
                return AuthOutcome("signup_failed", "Another crawl is creating the test account. Try again shortly.")

            attempt = _SignupAttempt(page, project.signup_email, password, secrets.token_hex(3))

            def note_refusal(response: Any) -> None:
                if response.request.method != "GET" and response.status >= 400 and self._allowed(response.url, project):
                    attempt.rejected_status = response.status

            page.on("response", note_refusal)
            try:
                problem, may_exist = self._complete_form(attempt)
            except PlaywrightError as exc:
                logger.warning("Sign-up form of project %s stopped: %s", project.id, type(exc).__name__)
                problem = "The sign-up form could not be completed: a field or its button did not respond."
                may_exist = False
            validate_target_url(page.url, allowed_domains=project.allowed_domains, allow_local=self.allow_local)

            if problem is not None and not may_exist:
                self._discard(profile)
                return AuthOutcome("signup_failed", problem)
            if not attempt.used_email and attempt.username:
                profile.encrypted_credentials = encrypt_credentials(self._login_fields(attempt.username, password))
                self.db.commit()
            if attempt.needs_verification:
                return self._needs_verification(profile)
            if problem is None and not password_field_visible(page):
                self.manager.save_storage_state(profile, context, urlparse(page.url)._replace(query="").geturl())

        outcome = self._log_in(profile, project, "signed_up")
        if outcome.authenticated:
            outcome.message = "Created one test account and signed in. It will be reused from now on."
        elif outcome.status == "login_failed":
            outcome.status = "signup_failed"
            outcome.message = (
                f"{problem or 'A test account was created, but it could not be used.'} {outcome.message} "
                "The login was kept so that no second account is made; delete it under authentication profiles "
                "to sign up again."
            )
        return outcome

    def _save_profile(
        self, project: Project, pages: _AuthPages, password: str, user_id: int | None
    ) -> AuthProfile | None:
        """Store the new login, or return None if another crawl has just created one."""
        self.db.commit()  # a new transaction, so the check below sees what other workers committed
        self.db.query(Project.id).filter(Project.id == project.id).with_for_update().one()
        if find_project_profile(self.db, project.id) is not None:
            self.db.commit()
            return None
        profile = AuthProfile(
            project_id=project.id,
            name="Automatic test account",
            module_type="frontend",
            auth_type="form_login",
            login_url=pages.login_url or pages.signup_url,
            instructions="Created by the crawler with the project's test inbox.",
            encrypted_credentials=encrypt_credentials(self._login_fields(str(project.signup_email), password)),
            is_active=True,
        )
        self.db.add(profile)
        self.db.flush()
        record_audit_event(
            self.db,
            user_id=user_id,
            project_id=project.id,
            action="auth_profile.auto_signup",
            entity_type="auth_profile",
            entity_id=profile.id,
            metadata={"environment_type": project.environment_type},
        )
        self.db.commit()
        self.db.refresh(profile)
        return profile

    @staticmethod
    def _login_fields(username: str, password: str) -> dict[str, str]:
        return {
            "username": username,
            "password": password,
            "username_selector": (
                'input[type="email"]:visible, input[name="email"]:visible, input[name="username"]:visible, '
                'form:has(input[type="password"]) input[type="text"]:visible'
            ),
            "password_selector": 'input[type="password"]',
            "submit_selector": (
                'form:has(input[type="password"], input[type="email"]) button[type="submit"]:visible, '
                'input[type="submit"]:visible, '
                'form:has(input[type="password"], input[type="email"]) button:not([type]):visible'
            ),
        }

    def _discard(self, profile: AuthProfile) -> None:
        """Remove a login whose account the site clearly did not create."""
        self.manager.delete_storage_state(profile)
        self.db.delete(profile)
        self.db.commit()

    def _complete_form(self, attempt: _SignupAttempt) -> tuple[str | None, bool]:
        """Fill and submit every step. Returns (problem, whether the account may exist all the same)."""
        page = attempt.page
        everything = False
        for _ in range(_MAX_SIGNUP_STEPS):
            captcha, otp = _detect_live_captcha_or_otp(page)
            if captcha or otp or has_auth_challenge(page):
                return "The sign-up asks for a CAPTCHA or a one-time code, which is never solved automatically.", False
            attempt.mentioned_email_check = asks_to_verify_email(page)
            before = page.url
            filled = self._fill_step(attempt, everything=everything)
            if filled is None:
                return "The sign-up form has no fields that can be filled in.", False
            attempt.rejected_status = None
            self._submit_button(page, filled).click(timeout=self.timeout_ms)
            state, detail = self._await_step(attempt, filled, before)
            if state == "done":
                if attempt.used_password:
                    return None, True
                return "The site signs people in with an emailed link or code instead of a password.", True
            if state == "next":
                everything = False
                continue
            if state == "unclear":
                return "The site did not say whether the account was created.", True
            if any(p in detail.lower() for p in _DUPLICATE_ACCOUNT_PATTERNS):
                return (
                    "The test inbox already has an account on this site. Add its login under authentication profiles, "
                    "or set another test inbox.",
                    False,
                )
            if everything:
                return f"The site refused the sign-up: {detail}", False
            everything = True  # the site may want fields it does not mark as required
        return "The sign-up form has too many steps.", False

    def _fill_step(self, attempt: _SignupAttempt, *, everything: bool) -> Locator | None:
        """Fill the mandatory fields of the visible step. Returns one of them, to find the form's button."""
        page = attempt.page
        form = discover_signup_form(page, max_steps=1, probe_dynamic=False)
        generator = AutoSignupDataGenerator(use_ai=False)
        attempt.seen_fields |= {self._field_key(f) for f in form.fields}
        filled: Locator | None = None
        for item in form.fields:
            if not item.visible or not item.enabled or item.field_type in ("hidden", "file"):
                continue
            if not (everything or self._is_mandatory(item)):
                continue
            if item.field_type == "checkbox" and not item.required and self._is_marketing(item):
                continue
            locator = _best_css_or_locator(page, item)
            if locator is None or locator.count() == 0:
                continue
            ticked = item.field_type in ("checkbox", "radio")
            if not ticked and locator.evaluate(_IS_TRAP_JS):
                continue
            value = self._value_for(item, attempt, generator)
            if value is None:
                continue
            self._enter(page, item, locator, value)
            if not ticked:
                filled = locator
        if filled is not None:
            self._tick_styled_consent(filled)
        return filled

    @staticmethod
    def _field_key(item: SignupFieldSchema) -> str:
        return item.name or f"{item.semantic_type}:{item.placeholder or item.label or ''}"

    @staticmethod
    def _is_mandatory(item: SignupFieldSchema) -> bool:
        return item.required or "*" in f"{item.label or ''} {item.placeholder or ''}" or item.semantic_type in _CORE_FIELDS

    @staticmethod
    def _is_marketing(item: SignupFieldSchema) -> bool:
        return bool(_MARKETING_RE.search(f"{item.name or ''} {item.label or ''}"))

    @staticmethod
    def _value_for(item: SignupFieldSchema, attempt: _SignupAttempt, generator: AutoSignupDataGenerator) -> Any:
        if item.semantic_type == "email":
            attempt.used_email = True
            return attempt.email
        if item.semantic_type in ("password", "confirm_password"):
            attempt.used_password = True
            return attempt.password
        value = generator._generate_valid_value(item, attempt.tag).value
        if item.semantic_type == "username":
            attempt.username = str(value)
        return value

    def _enter(self, page: Page, item: SignupFieldSchema, locator: Locator, value: Any) -> None:
        kind = item.field_type.lower()
        if kind == "checkbox":
            locator.check(timeout=self.timeout_ms)
        elif kind == "select":
            locator.select_option(str(value), timeout=self.timeout_ms)
        elif kind == "radio":
            page.locator(f'input[type="radio"][name="{item.name}"]').first.check(timeout=self.timeout_ms, force=True)
        elif kind in ("combobox", "listbox"):
            locator.click(timeout=self.timeout_ms)
            page.locator('[role="option"]:visible').first.click(timeout=self.timeout_ms)
        else:
            locator.fill(str(value), timeout=self.timeout_ms)

    @staticmethod
    def _form_of(field_locator: Locator) -> Locator:
        form = field_locator.locator("xpath=ancestor::form[1]")
        return form if form.count() > 0 else field_locator.page.locator("body")

    def _tick_styled_consent(self, field_locator: Locator) -> None:
        """Tick required consent boxes that the site hides behind its own drawing of a checkbox."""
        boxes = self._form_of(field_locator).locator('input[type="checkbox"]:not(:checked)')
        for box in boxes.all():
            label = box.evaluate(_CHECKBOX_LABEL_JS)
            if box.get_attribute("required") is None and (not _TERMS_RE.search(label) or _MARKETING_RE.search(label)):
                continue
            try:
                box.check(timeout=2000, force=True)
            except PlaywrightError:
                continue

    def _submit_button(self, page: Page, field_locator: Locator) -> Locator:
        """The button of the form that holds the filled field, never a same-named one in the page header."""
        form = self._form_of(field_locator)
        submit = form.locator(
            'button[type="submit"]:visible, input[type="submit"]:visible, button:not([type]):visible'
        )
        if submit.count() > 0:
            named = submit.filter(has_text=_STEP_BUTTON_RE)
            return named.last if named.count() > 0 else submit.last
        return form.get_by_role("button", name=_STEP_BUTTON_RE).last

    def _await_step(self, attempt: _SignupAttempt, filled: Locator, before: str) -> tuple[str, str]:
        """Wait for the site's answer: done, next (another step), refused (with its reason) or unclear."""
        page = attempt.page
        hidden = (attempt.password, attempt.email)
        deadline = time.monotonic() + max(self.timeout_ms / 1000, 10)
        gone_since: float | None = None
        shown = ""
        while time.monotonic() < deadline:
            page.wait_for_timeout(300)
            now = time.monotonic()
            try:
                if not attempt.mentioned_email_check and asks_to_verify_email(page):
                    attempt.needs_verification = True
                    return "done", ""
                asking = password_field_visible(page)
                shown = visible_errors(page, hidden)
                if _CREATED_RE.search(shown):
                    return "done", ""
                if asking and page.url != before and _LOGIN_RE.search(urlparse(page.url).path):
                    return "done", ""
                if attempt.used_password and not asking and attempt.rejected_status is None:
                    gone_since = gone_since or now
                    if now - gone_since >= 1.5:
                        return "done", ""
                    continue
                gone_since = None
                if attempt.rejected_status is None and self._new_step(attempt):
                    return "next", ""
                form = filled.locator("xpath=ancestor::form[1]")
                if attempt.rejected_status is not None or form.locator("input:invalid, select:invalid").count() > 0:
                    page.wait_for_timeout(1000)  # give the site time to show its reason
                    reason = visible_errors(page, hidden) or "it gave no reason"
                    code = f" (HTTP {attempt.rejected_status})" if attempt.rejected_status else ""
                    return "refused", f"{reason}{code}."
            except PlaywrightError:  # the page is navigating
                gone_since = None
        return ("refused", f"{shown}.") if shown else ("unclear", "")

    def _new_step(self, attempt: _SignupAttempt) -> bool:
        form = discover_signup_form(attempt.page, max_steps=1, probe_dynamic=False)
        return any(
            f.visible and f.field_type != "hidden" and self._field_key(f) not in attempt.seen_fields
            for f in form.fields
        )
