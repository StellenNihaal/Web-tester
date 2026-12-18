"""Finding the fields of a login form, also when the saved selectors do not fit the page."""
import re
import time

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Locator, Page

DEFAULT_USERNAME = 'input[type="email"], input[name="email"], input[name="username"]'
DEFAULT_PASSWORD = 'input[type="password"]'
DEFAULT_SUBMIT = 'button[type="submit"], input[type="submit"]'

_TEXT_INPUT = 'input[type="email"], input[type="text"], input[type="tel"], input:not([type])'
_NOT_A_LOGIN_FIELD = 'input[type="search"], [role="search"] input, [name*="search" i], [placeholder*="search" i], [name="q"]'
_LOGIN_BUTTON_RE = re.compile(r"^\s*(log\s?-?in|sign\s?-?in|log\s?on|continue|next|submit|enter)\s*$", re.IGNORECASE)
# How long the saved selector may take to appear before the page is searched without it.
_GRACE_S = 3.0


def _visible(scope: Page | Locator, selector: str | None) -> Locator | None:
    if not selector:
        return None
    try:
        found = scope.locator(selector).filter(visible=True)
        return found.first if found.count() else None
    except PlaywrightError:  # not a valid selector, or the page is navigating
        return None


def _form_of(field: Locator | None) -> Locator | None:
    if field is None:
        return None
    form = field.locator("xpath=ancestor::form[1]")
    return form if form.count() else None


def _guess_username(page: Page) -> Locator | None:
    """The text field in the password's form or, on a first step without a password, the only kind of text field."""
    form = _form_of(_visible(page, DEFAULT_PASSWORD))
    for scope in (form, page):
        if scope is None:
            continue
        fields = scope.locator(_TEXT_INPUT).and_(page.locator(f":not({_NOT_A_LOGIN_FIELD})")).filter(visible=True)
        if fields.count():
            return fields.first
    return None


def find_username(page: Page, selector: str | None, timeout_ms: int) -> Locator:
    """The username field: by the saved selector if that fits, otherwise by looking at the form."""
    started = time.monotonic()
    while True:
        waited = time.monotonic() - started
        field = _visible(page, selector or DEFAULT_USERNAME)
        if field is None and waited >= min(_GRACE_S, timeout_ms / 2000):
            field = _guess_username(page)
        if field is not None:
            return field
        if waited * 1000 >= timeout_ms:
            raise PlaywrightError("No username field was found.")
        page.wait_for_timeout(200)


def find_password(page: Page, selector: str | None) -> Locator | None:
    """The visible password field, or None while the site has not asked for it yet."""
    return _visible(page, selector) or _visible(page, DEFAULT_PASSWORD)


def submit(page: Page, field: Locator, selector: str | None, timeout_ms: int) -> None:
    """Press the button of the form that `field` is in; another form on the page may have one as well."""
    form = _form_of(field)
    scopes = [form] if form is not None else [page]
    for scope in scopes:
        button = _visible(scope, selector) or _visible(scope, DEFAULT_SUBMIT)
        if button is None:
            named = scope.get_by_role("button", name=_LOGIN_BUTTON_RE).filter(visible=True)
            button = named.first if named.count() else None
        if button is not None:
            button.click(timeout=timeout_ms)
            return
    outside = _visible(page, selector)  # some sites place the button outside the form
    if outside is not None:
        outside.click(timeout=timeout_ms)
    else:
        field.press("Enter", timeout=timeout_ms)
