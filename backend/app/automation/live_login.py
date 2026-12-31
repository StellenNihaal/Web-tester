"""Logging in by hand inside the app: a person sees and uses a browser that runs here, and the session is kept.

Works from any computer, also for a CAPTCHA, a one-time code or "Log in with Google". The program shows the page, passes
on clicks and keys, and types the saved account. It never answers a challenge. What a person types is neither logged nor
kept. The browser is reached only by the user who opened it, and never opens addresses of the internal network.

Playwright's objects belong to one thread, so each browser has its own; everything else talks to it through a queue.
"""
import base64
import logging
import queue
import secrets
import threading
import time
from typing import Any
from urllib.parse import urlparse

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import BrowserContext, Page, Request, Route, WebSocketRoute

from app.automation.auth_manager import AuthManager, has_auth_challenge, password_field_visible
from app.automation.browser_engine import BrowserEngine
from app.automation.frontend_executor import _SENSITIVE_MASK_INIT_JS
from app.automation.manual_login import _own_session, _type_login
from app.automation.page_readiness import wait_until_interactive
from app.database.session import SessionLocal
from app.models.auth_profile import AuthProfile
from app.models.project import Project
from app.security.access_control import record_audit_event
from app.security.credential_vault import decrypt_credentials, encrypt_credentials
from app.security.target_validation import TargetValidationError, is_domain_allowed, validate_target_url

logger = logging.getLogger(__name__)

WIDTH, HEIGHT = 1280, 800
TIME_LIMIT_S = 15 * 60
NOBODY_LOOKS_S = 45  # the window was closed without saying so
MAX_OPEN = 3
KEYS = frozenset(
    {"Enter", "Tab", "Shift+Tab", "Backspace", "Delete", "Escape", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"}
    | {"Home", "End", "PageUp", "PageDown", "Control+A"}
)
PROFILE_NAME = "Live browser login"

_open: dict[str, "LiveLogin"] = {}
_lock = threading.Lock()


class LiveLoginError(ValueError):
    """Shown to the user as it is."""


class LiveLogin:
    def __init__(self, *, user_id: int, project: Project, profile: AuthProfile | None, allow_local: bool) -> None:
        self.id = secrets.token_urlsafe(24)
        self.user_id, self.project_id = user_id, project.id
        self.profile_id = profile.id if profile else None
        self.allowed_domains = list(project.allowed_domains or [])
        self.allow_local = allow_local
        start = (profile.login_url if profile else None) or project.base_url
        self.start_url = validate_target_url(start, allowed_domains=self.allowed_domains, allow_local=allow_local)
        self.login_url = self.start_url
        self._creds = decrypt_credentials(profile.encrypted_credentials) if profile else {}
        self.state = "opening"  # opening, open, checking, saved, failed, closed
        self.message = ""
        self.url = self.start_url
        self.signed_in = False  # it looks like it; the person decides
        self.frame, self.picture = 0, b""
        self.version = 0
        self.looked_at = time.monotonic()
        self._commands: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=500)
        self._changed = threading.Condition()
        self._hosts: dict[str, bool] = {}
        self._blocked = False
        self._page: Page | None = None
        self._casts: dict[Page, Any] = {}
        self._result: tuple[dict[str, Any], str] | None = None
        self._thread = threading.Thread(target=self._run, name="live-login", daemon=True)

    # --- Called from requests ------------------------------------------------------------------

    @property
    def is_over(self) -> bool:
        return self.state in ("saved", "failed", "closed")

    def send(self, command: dict[str, Any]) -> None:
        try:
            self._commands.put_nowait(command)
        except queue.Full:
            pass  # the page hangs; more clicks do not help it

    def look(self, after: int, wait_s: float) -> dict[str, Any]:
        """The newest picture and state, as soon as there is something newer than `after`."""
        self.looked_at = time.monotonic()
        with self._changed:
            self._changed.wait_for(lambda: self.version > after, timeout=wait_s)
            self.looked_at = time.monotonic()
            return {
                "id": self.id, "state": self.state, "message": self.message, "url": self.url, "signed_in": self.signed_in,
                "version": self.version, "width": WIDTH, "height": HEIGHT,
                "picture": base64.b64encode(self.picture).decode() if self.picture and self.version > after else None,
            }

    def _tell(self, **values: Any) -> None:
        with self._changed:
            if all(getattr(self, k) == v for k, v in values.items()):
                return
            for key, value in values.items():
                setattr(self, key, value)
            self.version += 1
            self._changed.notify_all()

    # --- The browser's own thread ----------------------------------------------------------------

    def _run(self) -> None:
        try:
            with BrowserEngine(browser_type="chromium", headless=True) as engine:
                assert engine.browser is not None
                # A service worker would load things past the check of addresses.
                context = engine.browser.new_context(
                    viewport={"width": WIDTH, "height": HEIGHT}, service_workers="block", accept_downloads=False
                )
                context.set_default_timeout(15000)
                context.add_init_script(_SENSITIVE_MASK_INIT_JS)
                context.route("**/*", self._check_address)
                context.route_web_socket("**/*", self._check_socket)
                context.on("request", self._check_redirect)
                context.on("page", self._show_page)
                page = context.new_page()
                page.goto(self.start_url, wait_until="domcontentloaded", timeout=45000)
                self._tell(state="open", url=_shown(page.url))
                wait_until_interactive(page)
                if self._creds.get("password"):
                    _type_login(page, self._creds)
                self._creds = {}
                self._serve(context)
            if self._result is not None:
                self._keep(*self._result)
            elif not self.is_over:
                self._tell(state="closed", message="The browser was closed.")
        except PlaywrightError as exc:
            # The message of the error can quote what was typed.
            logger.warning("A live login stopped: %s", type(exc).__name__)
            self._tell(state="failed", message="The website could not be opened. Check its address, then try again.")
        except Exception:  # noqa: BLE001 - the window must learn that it is over
            logger.exception("A live login stopped")
            self._tell(state="failed", message="The browser stopped. Try again.")
        finally:
            self._creds, self._result, self.picture = {}, None, b""
            with _lock:
                _forget_old()

    def _is_public(self, address: str) -> bool:
        """A page must not use this browser to look into the internal network."""
        url = urlparse(address)
        if url.scheme in ("data", "blob", "about"):
            return True
        if url.scheme not in ("http", "https", "ws", "wss"):
            return False
        key = f"{url.hostname}:{url.port}"
        if key not in self._hosts:
            try:
                scheme = {"ws": "http", "wss": "https"}.get(url.scheme, url.scheme)
                validate_target_url(url._replace(scheme=scheme).geturl(), allow_local=self.allow_local)
                self._hosts[key] = True
            except (TargetValidationError, ValueError):
                self._hosts[key] = False
        return self._hosts[key]

    def _check_address(self, route: Route) -> None:
        if self._is_public(route.request.url):
            route.continue_()
        else:
            route.abort("blockedbyclient")

    def _check_socket(self, socket: WebSocketRoute) -> None:
        if self._is_public(socket.url):
            socket.connect_to_server()
        else:
            socket.close()

    def _check_redirect(self, request: Request) -> None:
        """Playwright does not ask before it follows a redirect. So nothing of what comes back is shown."""
        if request.redirected_from is not None and not self._is_public(request.url):
            self._blocked = True

    def _show_page(self, page: Page) -> None:
        """The newest window is shown, for example that of "Log in with Google"."""
        def closed(gone: Page) -> None:
            self._casts.pop(gone, None)
            if self._page is gone:
                left = [p for p in gone.context.pages if not p.is_closed() and p is not gone]
                self._page = left[-1] if left else None

        page.on("close", closed)
        self._page = page
        cast = page.context.new_cdp_session(page)
        self._casts[page] = cast

        def frame(event: dict[str, Any]) -> None:
            try:
                if self._page is page and not self._blocked:
                    self._tell(picture=base64.b64decode(event["data"]))
                cast.send("Page.screencastFrameAck", {"sessionId": event["sessionId"]})
            except PlaywrightError:
                pass  # the window was just closed

        cast.on("Page.screencastFrame", frame)
        cast.send("Page.startScreencast", {"format": "jpeg", "quality": 70, "maxWidth": WIDTH, "maxHeight": HEIGHT, "everyNthFrame": 1})

    def _serve(self, context: BrowserContext) -> None:
        end = time.monotonic() + TIME_LIMIT_S
        next_look = 0.0
        seen_password = False
        while True:
            now = time.monotonic()
            if now > end:
                self._tell(state="closed", message="The browser was open for 15 minutes and has been closed.")
                return
            if now - self.looked_at > NOBODY_LOOKS_S:
                self._tell(state="closed", message="Nobody was looking, so the browser was closed.")
                return
            if self._blocked:
                self._tell(state="failed", picture=b"", message="The website led to an address of the internal network, so the browser was closed.")
                return
            page = self._page
            if page is None:
                self._tell(state="closed", message="The website closed its window.")
                return
            try:
                while True:
                    command = self._commands.get_nowait()
                    if command["type"] == "close":
                        return
                    if command["type"] == "save":
                        self._result = self._finished(context)
                        if self._result is not None:
                            self._tell(state="checking", message="Checking the login in a new window")
                            return
                    else:
                        self._act(page, command)
            except queue.Empty:
                pass
            except PlaywrightError as exc:
                logger.debug("A click or key did not reach the page: %s", type(exc).__name__)
            try:
                page.wait_for_timeout(25)  # pictures arrive while waiting
                if now >= next_look:
                    next_look = now + 0.7
                    asks = password_field_visible(page)
                    seen_password = seen_password or asks
                    if asks and self._is_own(page):
                        self.login_url = _shown(page.url)
                    signed_in = seen_password and not asks and self._is_own(page) and not has_auth_challenge(page)
                    self._tell(url=_shown(page.url), signed_in=signed_in)
            except PlaywrightError:  # the page is loading, or the window was just closed
                time.sleep(0.02)

    def _is_own(self, page: Page) -> bool:
        return is_domain_allowed(urlparse(page.url).hostname or "", self.allowed_domains)

    @staticmethod
    def _act(page: Page, command: dict[str, Any]) -> None:
        kind = command["type"]
        if kind in ("move", "down", "up"):
            page.mouse.move(command["x"], command["y"])
            if kind == "down":
                page.mouse.down()
            elif kind == "up":
                page.mouse.up()
        elif kind == "wheel":
            page.mouse.move(command["x"], command["y"])
            page.mouse.wheel(0, command["y_by"])
        elif kind == "text":
            # Fields for a one-time code react to each key; a pasted text comes in one piece.
            if len(command["text"]) <= 3:
                page.keyboard.type(command["text"])
            else:
                page.keyboard.insert_text(command["text"])
        elif kind == "key" and command["key"] in KEYS:
            page.keyboard.press(command["key"])
        elif kind == "back":
            page.go_back(wait_until="commit", timeout=5000)
        elif kind == "reload":
            page.reload(wait_until="commit", timeout=10000)

    def _finished(self, context: BrowserContext) -> tuple[dict[str, Any], str] | None:
        """The session to keep. None, with the reason in `message`, while the login is not finished."""
        page = self._page
        assert page is not None
        try:
            if not self._is_own(page):
                self._tell(message="Finish the login first: this is not a page of the tested website.")
                return None
            if password_field_visible(page) or has_auth_challenge(page):
                self._tell(message="The website still asks for a login or a code. Finish that first.")
                return None
            url = urlparse(page.url)._replace(query="").geturl()  # a query may carry a login token
            own = type("Own", (), {"allowed_domains": self.allowed_domains})
            state = _own_session(context.storage_state(indexed_db=True), own)  # type: ignore[arg-type]
        except PlaywrightError:
            self._tell(message="The page is still loading. Try again in a moment.")
            return None
        if not state["cookies"] and not state["origins"]:
            self._tell(message="The website has not saved a login yet. Log in first.")
            return None
        return state, url

    def _keep(self, state: dict[str, Any], landing_url: str) -> None:
        """Save it, but only if a new browser is really logged in with it."""
        with SessionLocal() as db:
            project = db.get(Project, self.project_id)
            profile = db.get(AuthProfile, self.profile_id) if self.profile_id else None
            if project is None or (self.profile_id and profile is None):
                self._tell(state="failed", message="The project or the login was deleted meanwhile.")
                return
            is_new = profile is None
            if profile is None:
                profile = AuthProfile(
                    project_id=project.id, name=PROFILE_NAME, module_type="frontend", auth_type="form_login",
                    login_url=self.login_url, encrypted_credentials=encrypt_credentials({"by_hand": True}), is_active=True,
                )
                db.add(profile)
                db.commit()
            manager = AuthManager(db)
            manager.store_session(profile, state, landing_url)
            works = manager.session_works(profile, project, allow_local=self.allow_local)
            if works:
                self.profile_id = profile.id
            else:
                manager.forget_session(profile)
                if is_new:
                    db.delete(profile)
            record_audit_event(
                db, user_id=self.user_id, project_id=project.id, action="auth_profile.manual_login",
                entity_type="auth_profile", entity_id=self.profile_id, metadata={"success": works},
            )
            db.commit()
        if works:
            self._tell(state="saved", message=f"Logged in to {_shown(landing_url)}")
        else:
            self._tell(state="failed", message="The website did not accept this login in a new window. Log in again, and wait until you see your account before you save it.")


def _shown(url: str) -> str:
    return urlparse(url)._replace(query="", fragment="", params="").geturl()


def _forget_old() -> None:
    """Browsers that ended stay a little, so that their window can still read how."""
    for key, login in list(_open.items()):
        if login.is_over and time.monotonic() - login.looked_at > 120:
            del _open[key]


def start(*, user_id: int, project: Project, profile: AuthProfile | None, allow_local: bool) -> LiveLogin:
    login = LiveLogin(user_id=user_id, project=project, profile=profile, allow_local=allow_local)
    with _lock:
        _forget_old()
        for other in _open.values():
            if other.user_id == user_id and not other.is_over:
                other.send({"type": "close"})  # one window per person
        if sum(not o.is_over and o.user_id != user_id for o in _open.values()) >= MAX_OPEN:
            raise LiveLoginError("Too many live browsers are open at the moment. Try again in a few minutes.")
        _open[login.id] = login
    login._thread.start()
    return login


def find(login_id: str, *, user_id: int, project_id: int) -> LiveLogin | None:
    login = _open.get(login_id)
    return login if login is not None and (login.user_id, login.project_id) == (user_id, project_id) else None
