"""Puts the crawled selector in place of one the AI guessed for a field or button.

The AI sees the fields of a few pages only. For the others it may guess `input[name="name"]`, while the website
names the field `wire:model="name"`, or `button[type="submit"]` for a button that the crawl saw as "Create".
The crawl knows every page, so a guess that clearly means one crawled element is replaced by that element.
"""
import re
from typing import Any

from app.models.discovery import DiscoveredPage
from app.schemas.test_generation import FrontendActionStep, FrontendGeneratedCase
from app.services.setting_tests import _elements, _opener, reachable

_FIELD_ACTIONS = frozenset(
    {"fill", "type", "clear", "select", "select_option", "check", "uncheck", "toggle", "assert_value", "restore_value"}
)
_BUTTON_ACTIONS = frozenset({"click", "double_click"})
# The value that names a field in a selector: name="x", id="x", #x, wire:model.live="x", x-model="x", ...
_KEY_RE = re.compile(
    r"""\[\s*(?:name|id|wire\\?:model(?:\\?\.[\w-]+)*|x-model|v-model|ng-model|formcontrolname|data-[\w-]+)\s*[*^$]?=\s*["']([^"']+)["']\s*\]"""
    r"""|#([A-Za-z][\w-]*)"""
)
_SUBMIT_GUESS_RE = re.compile(r"type\s*=\s*[\"']?submit|^\s*button\s*$", re.I)
_SUBMIT_WORDS_RE = re.compile(r"^\W*(save|submit|create|update|add|apply|confirm)(\s+[\w-]+)?\W*$", re.I)
_FILLER_RE = re.compile(r"\b(field|input|box|dropdown|list|select|checkbox|button|the)\b", re.I)


def _keys(selector: str) -> set[str]:
    return {(a or b).casefold() for a, b in _KEY_RE.findall(selector or "")}


def _words(text: Any) -> str:
    return " ".join(_FILLER_RE.sub(" ", re.sub(r"[^\w\s]", " ", str(text or ""))).split()).casefold()


def _field_names(field: dict[str, Any]) -> set[str]:
    names = {_words(field.get(k)) for k in ("label", "near_text", "aria_label", "placeholder")}
    placeholder = re.sub(r"^\s*(enter|type|select|choose)\s+(your\s+|a\s+|the\s+)?", "", str(field.get("placeholder") or ""), flags=re.I)
    names.add(_words(placeholder))
    return {n for n in names if n}


def _one(found: list[str]) -> str | None:
    unique = list(dict.fromkeys(found))
    return unique[0] if len(unique) == 1 else None


def _crawled_field(step: FrontendActionStep, fields: dict[str, dict[str, Any]]) -> str | None:
    shown = {s: f for s, f in fields.items() if reachable(f) and not f.get("in_menu")}
    keys = _keys(step.selector or "")
    if keys:
        found = _same_field([s for s, f in shown.items() if keys & (_keys(s) | {str(f.get(k) or "").casefold() for k in ("name", "id")})], shown)
        if found:
            return found
    wanted = _words(step.target_description)
    if not wanted:
        return None
    return _same_field([s for s, f in shown.items() if wanted in _field_names(f)], shown)


def _same_field(selectors: list[str], fields: dict[str, dict[str, Any]]) -> str | None:
    """The crawled selector when all the selectors are one field (the crawl may know a field by two selectors)."""
    if len({id(fields[s]) for s in selectors}) != 1:
        return None
    field = fields[selectors[0]]
    return field.get("selector") if field.get("selector") in selectors else selectors[0]


def _crawled_button(step: FrontendActionStep, buttons: dict[str, dict[str, Any]]) -> str | None:
    shown = {s: b for s, b in buttons.items() if reachable(b) and not b.get("in_menu")}
    wanted = _words(step.target_description or step.text or step.accessible_name)
    if wanted:
        named = [s for s, b in shown.items() if _words(b.get("text") or b.get("aria_label") or b.get("title")) == wanted]
        if named:
            return _one(named)
    if _SUBMIT_GUESS_RE.search(step.selector or "") or _SUBMIT_WORDS_RE.match(str(step.target_description or "")):
        # "Save button" on a form whose only sending button says "Create" or "Update".
        return _one([s for s, b in shown.items() if _SUBMIT_WORDS_RE.match(str(b.get("text") or ""))])
    return None


def use_crawled_selectors(case: FrontendGeneratedCase, pages: dict[str, DiscoveredPage], route_of: Any) -> FrontendGeneratedCase:
    """The case with each guessed field or button selector replaced by the crawled one it clearly means."""
    page = pages.get(route_of(case.target_route))
    steps: list[FrontendActionStep] = []
    changed = False
    for step in case.steps:
        if step.action == "navigate" and step.url:
            page = pages.get(route_of(step.url))
        if page is not None and step.selector and step.action in _FIELD_ACTIONS | _BUTTON_ACTIONS:
            fields, buttons = _elements(page)
            if step.selector not in fields and step.selector not in buttons:
                found = _crawled_field(step, fields) if step.action in _FIELD_ACTIONS else _crawled_button(step, buttons)
                if found:
                    step = step.model_copy(
                        update={"selector": found, "alternative_selectors": [*step.alternative_selectors, step.selector]}
                    )
                    changed = True
        steps.append(step)
    return case.model_copy(update={"steps": steps}) if changed else case


def click_openers_first(case: FrontendGeneratedCase, pages: dict[str, DiscoveredPage], route_of: Any) -> FrontendGeneratedCase:
    """A field or button that a panel, tab or pop-up shows (`opened_by`) is hidden until its button is clicked:
    when the case uses it without opening it first, a click on that button is put before the step."""
    page = pages.get(route_of(case.target_route))
    opened: set[str] = set()
    steps: list[FrontendActionStep] = []
    for step in case.steps:
        if step.action == "navigate" and step.url:
            page = pages.get(route_of(step.url))
            opened = set()
        if page is not None and step.selector:
            fields, buttons = _elements(page)
            element = fields.get(step.selector) or buttons.get(step.selector)
            opener = _opener(element) if element and element.get("visible") is False else None
            if opener and opener not in opened and opener != step.selector:
                name = str((element.get("opened_by") or {}).get("text") or "").strip() or "panel"
                steps.append(FrontendActionStep(action="click", selector=opener, target_description=f"{name[:60]} (opens the form)"))
                opened.add(opener)
        if step.action in _BUTTON_ACTIONS and step.selector:
            opened.add(step.selector)
        steps.append(step)
    return case.model_copy(update={"steps": steps}) if len(steps) != len(case.steps) else case


def _listed(options: Any, wanted: str) -> bool:
    low = wanted.strip().casefold()
    return any(
        isinstance(o, dict) and (str(o.get("value")) == wanted or str(o.get("text") or "").strip().casefold() == low)
        for o in options or []
    )


def use_listed_choices(case: FrontendGeneratedCase, pages: dict[str, DiscoveredPage], route_of: Any) -> FrontendGeneratedCase:
    """A list step whose value the crawled list does not have (the AI made up "1" or "vokrio") gets the list's
    first real choice. A value that leaves the list empty ("") is kept: a test may be about that."""
    page = pages.get(route_of(case.target_route))
    steps: list[FrontendActionStep] = []
    for step in case.steps:
        if step.action == "navigate" and step.url:
            page = pages.get(route_of(step.url))
        if page is not None and step.action in ("select", "select_option") and step.selector and step.value:
            options = (_elements(page)[0].get(step.selector) or {}).get("options") or []
            real = [o for o in options if isinstance(o, dict) and o.get("value") and o.get("text")]
            if real and not _listed(options, str(step.value)):
                step = step.model_copy(update={"value": str(real[0]["text"])})
        steps.append(step)
    return case.model_copy(update={"steps": steps}) if any(a is not b for a, b in zip(steps, case.steps)) else case


def unreachable_step(case: FrontendGeneratedCase, pages: dict[str, DiscoveredPage], route_of: Any) -> str | None:
    """Why the case cannot run: it uses a field or button that the crawl found hidden and that no button of the page
    shows (for example a part of the page that the login used may not see). None when every step can be reached."""
    if any(step.action == "check_responsive" for step in case.steps):
        return None  # a phone-sized window shows other parts
    page = pages.get(route_of(case.target_route))
    clicked = False
    for step in case.steps:
        if step.action == "navigate" and step.url:
            page, clicked = pages.get(route_of(step.url)), False
            continue
        if page is None or not step.selector or step.action in ("assert_hidden", "wait_for_selector"):
            clicked = clicked or step.action in _BUTTON_ACTIONS
            continue
        fields, buttons = _elements(page)
        element = fields.get(step.selector) or buttons.get(step.selector)
        if element and not clicked and not reachable(element) and not element.get("in_menu"):
            name = step.target_description or step.selector
            return f"it uses “{name}”, which the crawl found hidden on this page for the login used and no button shows"
        clicked = clicked or step.action in _BUTTON_ACTIONS
    return None
