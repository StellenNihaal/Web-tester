"""Lists, checkboxes and switches that a website draws itself.

The real <select> or <input> is then tiny, transparent or hidden, and what a user sees and clicks lies over it.
That is normal, not a pop-up in the way: the visible part is used, as a user would.
"""
import time
from typing import Any

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Frame, Locator, Page

_WIDGETS = (
    ".select2, .select2-container, .ts-wrapper, .choices, .chosen-container, .selectize-control, "
    ".nice-select, .bootstrap-select, .ss-main"
)
_IS_STYLED_JS = """(el, widgets) => {
    const box = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    const tucked = box.width <= 2 || box.height <= 2 || style.opacity === '0' || style.visibility === 'hidden';
    const seen = (n) => !!n && n.getBoundingClientRect().width > 2 && n.getBoundingClientRect().height > 2
        && getComputedStyle(n).visibility !== 'hidden';
    if (el.tagName === 'SELECT') {
        const near = [el.nextElementSibling, el.previousElementSibling, el.parentElement && el.parentElement.closest(widgets)];
        return tucked && near.some((n) => n && n.matches(widgets) && seen(n));
    }
    if (!['checkbox', 'radio'].includes(el.type)) return false;
    const label = (el.labels || [])[0];
    if (!seen(label)) return false;
    if (tucked) return true;
    const top = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
    return !!top && top !== el && label.contains(top);
}"""
_OPTION_JS = """(el, wanted) => {
    const clean = (t) => (t || '').trim().replace(/\\s+/g, ' ');
    const all = Array.from(el.options);
    const o = all.find((o) => o.value === wanted) || all.find((o) => clean(o.textContent) === clean(wanted));
    return o ? {value: o.value, text: clean(o.textContent), selected: o.selected, disabled: o.disabled} : null;
}"""
_VALUES_JS = "(el) => Array.from(el.selectedOptions).map((o) => o.value)"
_CHOICES_JS = """(el) => el.tagName !== 'SELECT' ? null : Array.from(el.options).map((o) => ({
    value: o.value, text: (o.textContent || '').trim().replace(/\\s+/g, ' '), disabled: o.disabled}))"""


def _matching(choices: list[dict[str, Any]], wanted: str) -> dict[str, Any] | None:
    low = wanted.strip().casefold()
    for same in (lambda c: c["value"] == wanted, lambda c: c["text"].casefold() == low):
        found = next((c for c in choices if same(c)), None)
        if found:
            return found
    if not low:
        return None
    near = [c for c in choices if c["value"] and (low in c["text"].casefold() or (c["text"] and c["text"].casefold() in low))]
    return near[0] if len(near) == 1 else None


def closest_choice(locator: Locator, wanted: str, wait_ms: int) -> tuple[str | None, list[dict[str, Any]]]:
    """The value of the list's option that `wanted` means, and the list's real choices (not "Select ...").

    A list that the website fills after the page opens is waited for. (None, choices) when no option fits;
    (wanted, []) when the element is not a <select>.
    """
    deadline = time.monotonic() + wait_ms / 1000
    real: list[dict[str, Any]] = []
    while True:
        try:
            choices = locator.evaluate(_CHOICES_JS)
        except PlaywrightError:
            return wanted, []
        if choices is None:
            return wanted, []
        real = [c for c in choices if c["value"] and not c["disabled"]]
        found = _matching(choices, wanted)
        if found:
            return found["value"], real
        if time.monotonic() >= deadline or (real and time.monotonic() >= deadline - wait_ms / 2000):
            return None, real
        time.sleep(0.25)


def is_styled(locator: Locator) -> bool:
    """Whether the website shows something of its own in place of this list, checkbox or radio button."""
    try:
        return bool(locator.evaluate(_IS_STYLED_JS, _WIDGETS))
    except PlaywrightError:
        return False


def choose_option(page: Page | Frame, locator: Locator, wanted: str, timeout: int) -> None:
    if not is_styled(locator):
        locator.select_option(wanted, timeout=timeout)
        return
    option = locator.evaluate(_OPTION_JS, wanted)
    if option is not None and option["selected"] and locator.evaluate("(el) => el.multiple"):
        return  # a second click would take the choice away again
    if option is not None and not option["disabled"] and _choose_in_select2(page, locator, option, timeout):
        return
    locator.select_option(wanted, timeout=timeout, force=True)


def _choose_in_select2(page: Page | Frame, locator: Locator, option: dict[str, Any], timeout: int) -> bool:
    """Open the list and click the option; False when the list is of another make or did not take the click."""
    widget = locator.locator("xpath=following-sibling::*[1][contains(@class, 'select2')]")
    try:
        if widget.count() != 1:
            return False
        wait = min(timeout, 5000)
        widget.locator(".select2-selection").click(timeout=wait)
        results = page.locator(".select2-container--open .select2-results__option")
        results.get_by_text(option["text"], exact=True).or_(
            results.filter(has_text=option["text"])
        ).first.click(timeout=wait)
        if page.locator(".select2-container--open").count():  # a list with several choices stays open
            (page if isinstance(page, Page) else page.page).keyboard.press("Escape")
        return option["value"] in locator.evaluate(_VALUES_JS)
    except PlaywrightError:
        return False


def set_ticked(locator: Locator, wanted: bool, timeout: int) -> None:
    if not is_styled(locator):
        locator.set_checked(wanted, timeout=timeout)
        return
    if locator.is_checked() != wanted:
        # Near the left edge: a label may hold a link further on, such as "I accept the terms".
        label = locator.evaluate_handle("(el) => el.labels[0]").as_element()
        label.scroll_into_view_if_needed(timeout=timeout)
        box = label.bounding_box() or {"height": 2}
        label.click(position={"x": 5, "y": box["height"] / 2}, timeout=timeout)
    if locator.is_checked() != wanted:
        locator.set_checked(wanted, timeout=timeout, force=True)
