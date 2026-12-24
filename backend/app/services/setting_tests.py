"""Makes generated tests prove something: a changed setting is saved, checked after opening the page again, and put back.

The AI often stops after "tick Arabic" and then looks for the word "Arabic", which is always on the page.
"""
import re
from typing import Any

from app.models.discovery import DiscoveredPage
from app.schemas.test_generation import FrontendActionStep, FrontendGeneratedCase

CHANGING_ACTIONS = frozenset({"fill", "type", "clear", "select", "select_option", "check", "uncheck", "toggle"})
_CLICKS = frozenset({"click", "double_click", "press"})
_MAX_CHANGES = 3

_SAVE_RE = re.compile(r"^\W*(save|update|apply|submit)(\s+(changes?|settings?|all))?\W*$", re.I)
_CREATE_RE = re.compile(r"^\W*(save|submit|create|add)(\s+\w+)?\W*$", re.I)
_SETTINGS_PAGE_RE = re.compile(r"setting|preference|config|customi[sz]|branding|theme|\bedit\b", re.I)
# Changing these, even for a moment, can lock people out, stop payments or messages, or alter what others may do.
_KEEP_OUT_PAGE_RE = re.compile(
    r"pay|stripe|billing|subscription|twil|sms|smtp|e?mail|slack|sales.?force|whatsapp|integration|webhook|\bapi\b"
    r"|password|security|login|two.?factor|2fa|role|permission|staff|user|domain",
    re.I,
)
_KEEP_OUT_FIELD_RE = re.compile(
    # Not "token" alone: in a queue system that is a visitor's number.
    r"password|e-?mail|phone|(access|auth|bot|bearer|api)[ _-]?token|secret|\bkey\b|api|domain|url|two.?factor|2fa|otp|login|session|maintenance", re.I
)
_SEARCH_RE = re.compile(r"search|filter|find|query", re.I)
_NEGATIVE_RE = re.compile(
    r"invalid|empty|blank|without|missing|reject|error|required|cancel|mismatch|too (long|short)|not (be )?(saved|accepted)",
    re.I,
)
_SENDS_RE = re.compile(
    r"\b(save|submit|create|add|update|publish|send|book|register|sign ?up|confirm|import|upload)\b", re.I
)
# Change something at once, without a form.
_ACTS_RE = re.compile(r"\b(next call|call next)\b", re.I)
_REFUSED_RE = re.compile(
    r"\b(reject|refuse|prevent|invalid|unregistered|unknown|non-?existent|wrong|empty|blank|missing|mismatch|duplicate|errors?|do(es)? not match"
    r"|too (long|short)|not (be )?(saved|accepted|created))",
    re.I,
)
_TEXT_TYPES = frozenset({"text", "textarea", "email", "number", "tel"})
_NAME_KEYS = ("text", "label", "aria_label", "title", "placeholder", "name", "id")


def _elements(page: DiscoveredPage) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """The page's fields and buttons by the selectors that a test may use for them."""
    from app.services.prompt_templates import _field_selector

    raw = page.interactive_elements if isinstance(page.interactive_elements, dict) else {}
    fields: dict[str, dict[str, Any]] = {}
    for form in [*(raw.get("forms") or []), {"fields": raw.get("standalone_inputs") or []}]:
        if not isinstance(form, dict):
            continue
        for field in form.get("fields") or []:
            if isinstance(field, dict):
                for selector in (field.get("selector"), _field_selector(field, form.get("id"))):
                    if selector:
                        fields.setdefault(selector, field)
    buttons = {
        b["selector"]: b for b in raw.get("buttons") or [] if isinstance(b, dict) and b.get("selector")
    }
    return fields, buttons


def reachable(element: dict[str, Any]) -> bool:
    """Shown when the page loads, or shown by a button of the page (`opened_by`, noted by the crawl)."""
    return element.get("visible") is not False or bool(element.get("opened_by"))


def _opener(element: dict[str, Any]) -> str | None:
    opener = element.get("opened_by")
    return str(opener.get("selector")) if isinstance(opener, dict) and opener.get("selector") else None


def _name_of(element: dict[str, Any], keys: tuple[str, ...] = _NAME_KEYS) -> str:
    return next((str(element[k]).strip() for k in keys if str(element.get(k) or "").strip()), "")


def has_own_name(button: dict[str, Any]) -> bool:
    return bool(_name_of(button))


def saves_data(title: str, steps: list[FrontendActionStep]) -> bool:
    """Whether the test fills in a form and sends it, so that the website creates or changes something.

    A test of a refusal (empty name, invalid address) sends the form too, but the website should save nothing.
    """
    entered = False
    for step in steps:
        words = " ".join(str(v) for v in (step.target_description, step.text, step.name, step.accessible_name) if v)
        if step.action == "navigate":
            entered = False
        elif step.action in CHANGING_ACTIONS:
            if "{{AUTH_" in str(step.value or ""):
                return False  # a login
            entered = entered or not _SEARCH_RE.search(f"{words} {step.selector or ''}")
        elif step.action in _CLICKS:
            if _ACTS_RE.search(words):
                return True
            if entered and _SENDS_RE.search(words) and not _REFUSED_RE.search(title):
                return True
    return False


def _save_button(buttons: dict[str, dict[str, Any]], names: re.Pattern[str] = _SAVE_RE) -> str | None:
    """The page's only Save button; None when there is none or when it is not clear which one to use."""
    found = [
        selector
        for selector, b in buttons.items()
        if reachable(b)
        and not b.get("in_menu")
        and names.match(_name_of(b, ("text", "aria_label", "title")))
    ]
    return found[0] if len(found) == 1 else None


def choose_required_lists(case: FrontendGeneratedCase, pages: dict[str, DiscoveredPage], route_of: Any) -> FrontendGeneratedCase:
    """Fill in each required field that a "create" test forgot (a list: its first choice; a text: a test value);
    the website would refuse the form without it. Passwords are left to the run, which makes one up."""
    from app.services.prompt_templates import _prune_element

    page = pages.get(route_of(case.target_route))
    if page is None or _NEGATIVE_RE.search(f"{case.title} {case.expected_result}"):
        return case
    fields, buttons = _elements(page)
    create = _save_button(buttons, _CREATE_RE)
    save = next((n for n, s in enumerate(case.steps) if s.action == "click" and s.selector == create), None)
    if save is None or not any(
        s.action == "navigate" and s.url and route_of(s.url) != route_of(case.target_route) for s in case.steps[save:]
    ):
        return case
    used = {id(fields[s.selector]) for s in case.steps[:save] if s.selector in fields}
    panel = _opener(buttons[create])  # only the fields of the form that this button sends
    missing: list[FrontendActionStep] = []
    for selector, field in fields.items():
        options = [o for o in field.get("options") or [] if isinstance(o, dict) and o.get("value") and o.get("text")]
        kind = field.get("type") or field.get("tag")
        if (
            id(field) in used
            or not reachable(field)
            or _opener(field) != panel
            or field.get("in_menu")
            or not _prune_element(field).get("required")
            or (field.get("tag") == "select" and not options)
            or (field.get("tag") != "select" and kind not in _TEXT_TYPES)
        ):
            continue
        used.add(id(field))
        name = re.sub(r"[\s*]+$", "", str(field.get("label") or field.get("near_text") or field.get("placeholder") or "required"))
        if field.get("tag") == "select":
            step = FrontendActionStep(action="select", selector=selector, value=options[0]["text"], target_description=f"{name} list")
        else:
            value = {"email": "qa{{UNIQUE}}@example.com", "number": "1", "tel": "5550100"}.get(kind, f"QA {name[:30]} {{{{UNIQUE}}}}")
            step = FrontendActionStep(action="fill", selector=selector, value=value, target_description=f"{name} field")
        missing.append(step)
    if not missing:
        return case
    return case.model_copy(update={"steps": [*case.steps[:save], *missing, *case.steps[save:]]})


_MADE_UP_OLD_VALUE_RE = re.compile(r"^\W*(original|previous|old|initial|default)\b", re.I)


def put_back_for_real(case: FrontendGeneratedCase) -> FrontendGeneratedCase:
    """An edit test that "puts the old value back" by typing "Original Name" renames the record for good.
    The tool knows the value the field had before the test, so it puts back that one (restore_value)."""
    changed: set[str] = set()
    steps: list[FrontendActionStep] = []
    for step in case.steps:
        if step.action == "fill" and step.selector in changed and _MADE_UP_OLD_VALUE_RE.match(str(step.value or "")):
            step = FrontendActionStep(action="restore_value", selector=step.selector, target_description=step.target_description)
        elif step.action in CHANGING_ACTIONS and step.selector:
            changed.add(step.selector)
        steps.append(step)
    if all(a is b for a, b in zip(steps, case.steps)):
        return case
    return case.model_copy(update={"steps": steps})


def unclear_click(case: FrontendGeneratedCase, pages: dict[str, DiscoveredPage], route_of: Any) -> str | None:
    """Why a click of the case is a guess: nothing on the crawled page says what the button does."""
    page = pages.get(route_of(case.target_route))
    for number, step in enumerate(case.steps):
        if step.action == "navigate" and step.url:
            page = pages.get(route_of(step.url))
        if step.action not in ("click", "double_click") or page is None:
            continue
        button = _elements(page)[1].get(str(step.selector or ""))
        if button is None or has_own_name(button):
            continue
        following = case.steps[number + 1] if number + 1 < len(case.steps) else None
        if button.get("in_menu") or (following is not None and following.action in ("assert_url", "assert_title")):
            return "it clicks a button without a name and only guesses what that button does"
    return None


def _is_plain_setting(step: FrontendActionStep, field: dict[str, Any]) -> bool:
    words = " ".join(str(field.get(k) or "") for k in (*_NAME_KEYS, "near_text", "selector"))
    return (
        field.get("type") not in ("password", "file", "email", "tel", "hidden", "search")
        and field.get("visible") is not False
        and not field.get("in_menu")
        and "{{AUTH_" not in str(step.value or "")
        and not _SEARCH_RE.search(words)
        and not _KEEP_OUT_FIELD_RE.search(f"{words} {step.target_description or ''}")
    )


def _texts_always_shown(fields: dict[str, Any], buttons: dict[str, Any]) -> set[str]:
    texts = [str(e.get(k) or "") for e in (*fields.values(), *buttons.values()) for k in ("text", "label", "near_text")]
    texts += [str(o.get("text") or "") for f in fields.values() for o in f.get("options") or [] if isinstance(o, dict)]
    return {" ".join(t.split()).casefold() for t in texts if t.strip()}


def _step(action: str, like: FrontendActionStep) -> FrontendActionStep:
    return FrontendActionStep(action=action, selector=like.selector, target_description=like.target_description)


def _save_and_check(case: FrontendGeneratedCase, changes: list[FrontendActionStep], save: str) -> FrontendGeneratedCase:
    def open_page() -> FrontendActionStep:
        return FrontendActionStep(action="navigate", url=case.target_route)

    click_save = FrontendActionStep(action="click", selector=save, target_description="Save button")
    checks = [_step("assert_value", c) for c in changes]
    # `toggle` also works when the box is ticked already; ticking it again would prove nothing.
    doing = [_step("toggle", c) if c.action in ("check", "uncheck", "toggle") else c for c in changes]
    steps = [
        open_page(), *doing, click_save, open_page(), *checks,
        *(_step("restore_value", c) for c in changes), click_save, open_page(), *checks,
    ]
    return case.model_copy(
        update={
            "title": case.title if re.search(r"\bsave", case.title, re.I) else f"{case.title[:220]}, save it and check it",
            "description": "Changes the setting, saves it, opens the page again to see that the change was kept, "
            "and then puts the old setting back and saves that.",
            "expected_result": "The changed setting is still there after the page was opened again. "
            "At the end the old setting is back.",
            "steps": steps,
            "is_destructive": True,
        }
    )


def strengthen(
    case: FrontendGeneratedCase, pages: dict[str, DiscoveredPage], route_of: Any, *, may_change_data: bool
) -> FrontendGeneratedCase:
    """Complete a case that changes a setting without saving it, or without looking whether it was kept."""
    if any(s.action == "restore_value" for s in case.steps):
        return case.model_copy(update={"is_destructive": True})
    route = route_of(case.target_route)
    page = pages.get(route)
    if page is None or any(s.action == "navigate" and s.url and route_of(s.url) != route for s in case.steps):
        return case
    fields, buttons = _elements(page)
    changes = [s for s in case.steps if s.action in CHANGING_ACTIONS]
    clicks = [s for s in case.steps if s.action in _CLICKS]
    if not changes or any(
        str(s.selector or "") not in fields or not _is_plain_setting(s, fields[str(s.selector)]) for s in changes
    ):
        return case

    save = _save_button(buttons)
    about = f"{page.route_path} {page.title or ''}".replace("-", " ").replace("_", " ").replace("/", " ")
    if (
        may_change_data
        and save
        and len({s.selector for s in changes}) == len(changes) <= _MAX_CHANGES
        and all(s.action == "click" and s.selector == save for s in clicks)
        and _SETTINGS_PAGE_RE.search(about)
        and not _KEEP_OUT_PAGE_RE.search(about)
        and not _NEGATIVE_RE.search(f"{case.title} {case.expected_result}" if clicks else case.title)
        and not any(s.action in ("fill", "type") and not s.value for s in changes)
    ):
        return _save_and_check(case, changes, save)
    if clicks:
        return case

    # Nothing is saved: at least look at the field itself, not at words that are on the page anyway.
    always = _texts_always_shown(fields, buttons) | {str(s.value).casefold() for s in changes if s.value}
    last = changes[-1]
    steps: list[FrontendActionStep] = []
    replaced = False
    for step in case.steps:
        expected = " ".join(str(step.expected_text or "").split()).casefold()
        if step.action == "assert_text" and expected and any(expected in text for text in always):
            if not replaced:
                steps.append(_step("assert_value", last))
            replaced = True
        else:
            steps.append(step)
    if not replaced:
        return case
    note = " The change is not saved."
    if save and not may_change_data:
        note = " The change is not saved, because the project is set to production."
    return case.model_copy(update={"steps": steps, "expected_result": f"{case.expected_result.rstrip('. ')}.{note}"})
