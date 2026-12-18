"""Reading, changing and putting back a field, for tests that save a setting and look whether it was kept.

A test may name a field in `toggle`, `assert_value` or `restore_value`. Only those fields are remembered:
`original` is the value before the test touched it, `now` the value that it must have.
"""
from typing import Any

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Locator, Page

from app.automation.styled_controls import set_ticked

SETTING_ACTIONS = frozenset({"toggle", "assert_value", "restore_value"})

# A radio button has no value of its own for a user: what counts is which one of its group is chosen.
_GROUP_JS = """
const group = (el) => {
    const all = Array.from(document.querySelectorAll('input[type="radio"]'));
    for (const attr of el.getAttributeNames()) {
        if (/^(name|formcontrolname|(wire:|x-|v-|ng-)model.*)$/.test(attr)) {
            const same = all.filter((r) => r.getAttribute(attr) === el.getAttribute(attr));
            if (same.length > 1) return same;
        }
    }
    for (let box = el.parentElement; box && box !== document.body; box = box.parentElement) {
        const inside = all.filter((r) => box.contains(r));
        if (inside.length > 1) return inside;
    }
    return [el];
};
"""
_STATE_JS = "(el) => {" + _GROUP_JS + """
    if (el.type === 'checkbox') return el.checked;
    if (el.type === 'radio') return group(el).findIndex((r) => r.checked);
    if (el.tagName === 'SELECT' && el.multiple) return Array.from(el.selectedOptions).map((o) => o.value);
    return el.value;
}"""
_NTH_RADIO_JS = "([el, n]) => {" + _GROUP_JS + " return group(el)[n]; }"
_OTHER_RADIO_JS = "(el) => {" + _GROUP_JS + " return group(el).findIndex((r) => !r.checked && !r.disabled); }"


def remembered_fields(steps: list[dict[str, Any]]) -> set[str]:
    return {str(s["selector"]) for s in steps if s.get("action") in SETTING_ACTIONS and s.get("selector")}


def field_state(locator: Locator) -> bool | int | str | list[str]:
    return locator.evaluate(_STATE_JS)


def same_state(left: Any, right: Any) -> bool:
    """A site may save "#AABBCC" as "#aabbcc" or drop a space at the end; that is still the same setting."""
    if isinstance(left, str) and isinstance(right, str):
        return " ".join(left.split()).casefold() == " ".join(right.split()).casefold()
    return left == right


def state_in_words(locator: Locator, state: Any) -> str:
    if isinstance(state, bool):
        return "ticked" if state else "not ticked"
    if isinstance(state, int):
        return "no option chosen" if state < 0 else f"option {state + 1} chosen"
    if locator.get_attribute("type") == "password":
        return "a hidden value"
    return f"'{str(state)[:80]}'"


def set_state(locator: Locator, state: Any, timeout: int) -> None:
    if isinstance(state, bool):
        set_ticked(locator, state, timeout)
    elif isinstance(state, int):
        if state >= 0:  # no radio button can be un-chosen again
            handle = locator.page.evaluate_handle(_NTH_RADIO_JS, [locator.element_handle(), state]).as_element()
            if not handle.is_checked():
                # The label, as for a checkbox: many sites hide the round button itself.
                label = handle.evaluate_handle("(el) => (el.labels || [])[0] || el").as_element()
                label.click(timeout=timeout)
            if not handle.is_checked():
                handle.check(timeout=timeout, force=True)
    elif locator.evaluate("(el) => el.tagName === 'SELECT'"):
        locator.select_option(value=state, timeout=timeout, force=True)
    else:
        locator.fill(state, timeout=timeout)


def opposite_state(locator: Locator) -> bool | int | None:
    """What `toggle` changes the field to; None when it is neither a checkbox nor a group of radio buttons."""
    state = field_state(locator)
    if isinstance(state, bool):
        return not state
    if isinstance(state, int):
        if not locator.is_checked():  # choose the option that the test names
            return locator.evaluate("(el) => {" + _GROUP_JS + " return group(el).indexOf(el); }")
        other = locator.evaluate(_OTHER_RADIO_JS)
        return other if other >= 0 else None
    return None


_MESSAGES_JS = """() => {
    const found = [];
    const where = '[role="alert"], .invalid-feedback, .error, .error-message, .text-danger, [class*="text-red"], '
        + '[class*="text-error"], .alert, .toast, .swal2-html-container, .swal2-title';
    for (const el of document.querySelectorAll(where)) {
        if (el.closest('.phpdebugbar') || !el.getClientRects().length || el.matches('button, a')) continue;
        const text = (el.innerText || '').trim().replace(/\\s+/g, ' ');
        if (text.length > 4 && text.length <= 200 && !found.includes(text)) found.push(text);
    }
    return found.slice(0, 5);
}"""


def visible_messages(page: Page) -> list[str]:
    """Error and success messages that the page shows at the moment."""
    try:
        return [str(m) for m in page.evaluate(_MESSAGES_JS)]
    except (PlaywrightError, TypeError):
        return []


def run_and_wait_for_server(page: Page, act: Any, *, quiet_ms: int = 600, max_ms: int = 10000) -> None:
    """Run `act` (a click on Save) and wait until the requests it starts are answered.

    Leaving the page at once would cancel the saving, and the test would blame the website for it.
    """
    open_requests: set[Any] = set()

    def started(request: Any) -> None:
        if request.resource_type in ("xhr", "fetch", "document"):
            open_requests.add(request)

    def ended(request: Any) -> None:
        open_requests.discard(request)

    page.on("request", started)
    page.on("requestfinished", ended)
    page.on("requestfailed", ended)
    try:
        act()
        quiet = waited = 0
        while quiet < quiet_ms and waited < max_ms:
            page.wait_for_timeout(100)
            waited += 100
            quiet = 0 if open_requests else quiet + 100
    finally:
        for name, handler in (("request", started), ("requestfinished", ended), ("requestfailed", ended)):
            try:
                page.remove_listener(name, handler)
            except (KeyError, ValueError, PlaywrightError):
                pass
