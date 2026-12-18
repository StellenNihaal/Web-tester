"""Watches every step of a running browser test.

* Did the step do anything? A field must keep what was typed, a click must change something.
* Can the test go on after a step that did not work? If so, the rest of the approved steps still run.

The rules are fixed. Nothing here asks an AI, adds a step or turns a problem into a clean pass.
"""
import re
from dataclasses import dataclass
from typing import Any

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from app.automation.click_choice import RISKY_RE, wanted_name

MAX_PROBLEMS = 3
# After the first problem the website is not given the full time again for every step that depends on it.
SHORT_TIMEOUT_MS = 5000

_CLICKS = frozenset({"click", "double_click", "press"})
_LOOKING = frozenset({"hover", "focus", "scroll", "screenshot"})
_TYPING = frozenset({"fill", "type"})
# Nothing that comes after one of these could say anything about the website.
_STOP_CODES = frozenset(
    {
        "browser_infrastructure_failure", "captcha_intervention_required", "authentication_required",
        "network_failure", "third_party_resource_failure", "test_definition_error",
    }
)
_CLOSES_A_POP_UP_RE = re.compile(
    r"^(close|dismiss|skip|hide|got it|not now|no,? thanks|accept|reject|decline|allow)\b.*"
    r"\b(pop-?up|cookies?|banner|welcome|tour|tutorial|notice|newsletter|dialog|modal|overlay)\b",
    re.I,
)
_MARK_JS = """() => {
    const copy = document.body ? document.body.cloneNode(true) : null;
    if (!copy) return [location.href, ''];
    copy.querySelectorAll('[id^="__wt_"], script, style').forEach((n) => n.remove());
    let hash = 0;
    const text = copy.innerHTML;
    for (let i = 0; i < text.length; i++) hash = (hash * 31 + text.charCodeAt(i)) | 0;
    const fields = Array.from(document.querySelectorAll('input, select, textarea'))
        .map((f) => (f.type === 'checkbox' || f.type === 'radio' ? f.checked : f.value.length)).join();
    const focus = document.activeElement;
    const inField = focus && ['INPUT', 'TEXTAREA', 'SELECT'].includes(focus.tagName) ? 'field ' + (focus.name || focus.id) : '';
    return [[location.href, hash, fields, Math.round(scrollY)].join('|'), inField];
}"""


@dataclass
class StepProblem:
    """A step that did not work, with what is needed to report it after the rest of the test has run."""

    index: int
    error: Exception
    action: str | None
    selector: Any
    page_url: str | None
    screenshot: bytes | None
    diagnostics: Any
    minor: bool


def is_check(step: dict[str, Any]) -> bool:
    action = str(step.get("action") or "")
    return action.startswith(("assert_", "wait_for_")) or action == "check_responsive"


def page_mark(page: Page, ctx: dict[str, Any]) -> tuple[Any, ...] | None:
    """Changes when the page, a field, the address, a pop-up window or the traffic with the server changes."""
    try:
        seen = page.evaluate(_MARK_JS)
        return seen, len(page.context.pages), len(ctx.get("responses_log") or ()), len(ctx.get("dialogs_log") or ())
    except PlaywrightError:  # the page is just being left, which is a change as well
        return None


def _same(before: tuple[Any, ...], after: tuple[Any, ...] | None) -> bool:
    if after is None or before[1:] != after[1:] or before[0][0] != after[0][0]:
        return False
    return not after[0][1] or before[0][1] == after[0][1]  # only going into a field counts, not leaving one


def click_note(page: Page, before: tuple[Any, ...] | None, ctx: dict[str, Any]) -> str | None:
    """A sentence when a click had no effect that anyone could see."""
    if before is None or not _same(before, page_mark(page, ctx)):
        return None
    try:
        page.wait_for_timeout(800)
    except PlaywrightError:
        return None
    return "Nothing changed on the page after this click." if _same(before, page_mark(page, ctx)) else None


def _plain(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).lower()


def field_lost_text(page: Page, step: dict[str, Any], wanted: str, ctx: dict[str, Any]) -> bool | None:
    """True when the field is empty although something was typed, None when it shows something else."""
    from app.automation.playwright_services import LocatorService

    try:
        locator, _ = LocatorService.build_locator_from_spec(ctx.get("active_frame") or page, step)
        if not wanted or locator is None or locator.count() != 1:
            return False
        shown = locator.input_value(timeout=1000)
    except PlaywrightError:  # not a normal field, or it is gone because the website went on by itself
        return False
    if not shown:
        return True
    # A field may write the same thing in its own way, such as "0501 234" for "0501234".
    return False if _plain(wanted) in _plain(shown) or _plain(shown) in _plain(wanted) else None


def is_minor(step: dict[str, Any], code: str) -> bool:
    """Whether the test proves the same without this step: looking around, or closing a pop-up that did not come."""
    if step.get("action") in _LOOKING:
        return True
    return (
        step.get("action") == "click"
        and code in ("element_not_found", "element_hidden")
        and bool(_CLOSES_A_POP_UP_RE.search(wanted_name(step)))
    )


def _is_there(page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> bool:
    from app.automation.playwright_services import LocatorService

    try:
        locator, _ = LocatorService.build_locator_from_spec(ctx.get("active_frame") or page, step)
        if locator is None:  # it needs no element, such as a check of the address
            return is_check(step)
        locator.first.wait_for(state="visible", timeout=3000)
        return True
    except PlaywrightError:
        return False


def can_carry_on(
    page: Page, code: str, message: str, steps: list[dict[str, Any]], index: int, problems: int, ctx: dict[str, Any]
) -> bool:
    """Whether the steps after steps[index], which did not work, can run and still mean what was approved."""
    step, rest = steps[index], steps[index + 1:]
    if not rest or problems >= MAX_PROBLEMS or code in _STOP_CODES or page.is_closed():
        return False
    if step.get("action") == "navigate" or message.startswith("Not clicked on purpose") or "allowed domains" in message:
        return False
    # Deleting or paying was approved for the state that the test expected, and that is not the state now.
    if any(s.get("action") in _CLICKS and RISKY_RE.search(f"{wanted_name(s)} {s.get('selector') or ''}") for s in rest):
        return False
    if is_check(step):
        return True
    # The old text is gone and the new one is not there: the next Save would store an empty field.
    if any(s.get("action") == "clear" and s.get("selector") == step.get("selector") for s in steps[:index]):
        return False
    following = rest[0]
    if following.get("action") in ("navigate", "assert_hidden", "scroll", "screenshot"):
        return True
    return _is_there(page, following, ctx)
