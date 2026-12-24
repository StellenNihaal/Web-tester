"""Look inside a page: open its panels, tabs and pop-ups and note which fields each one shows.

Many apps keep most of their features on one address: "Create Assistant", the ✎ of a row or a "Settings" tab
shows fields that are hidden when the page loads. The crawler saw those fields but not how to reach them, so the
tests could not use them. Here the crawler clicks the buttons that only open something, one at a time, and notes
for every field that appears which button opened it (`opened_by`).

Nothing on the website may change while doing so:
- only buttons whose name or role says that they open something are clicked, never Save, Delete, Send, Call ...;
- every request that could change data (anything but GET, HEAD and OPTIONS) is stopped before it leaves the browser;
- a click that leaves the page or opens a new window is undone, and the page is opened again after each panel.
"""
import logging
import re
import time
from typing import Any

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from app.services.website_analyzer import _DOM_INSPECTION_SCRIPT

logger = logging.getLogger(__name__)

# A name that says the button shows something: a form to create or edit, a tab, details, settings.
_OPENS_RE = re.compile(
    r"^\W*(\+|✎|✏|⚙|edit|create|new|add|configure|settings?|setup|set up|details?|view|open|show|manage|more|options|"
    r"customi[sz]e|advanced|preferences|profile)\b|^\W*[✎✏⚙+]\W*$|\b(settings|details|options|configuration)\W*$",
    re.I,
)
# Never clicked, whatever else the name says: these do something instead of showing something.
_ACTS_RE = re.compile(
    r"\b(save|delete|remove|send|submit|confirm|apply|start|stop|call|dial|talk|chat|pay|buy|purchase|upgrade|"
    r"subscribe|checkout|generate|test|publish|import|upload|export|download|reset|clear|log ?out|sign ?out|"
    r"disconnect|deactivate|disable|enable|cancel|close|archive|approve|reject|book|invite|share|copy|duplicate|"
    r"refresh|sync|run|execute|retry|tour)\b",
    re.I,
)
_READ_ONLY_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
MAX_OPENERS = 15
TIME_BUDGET_S = 40.0


def _name(button: dict[str, Any]) -> str:
    return " ".join(str(button.get(k) or "") for k in ("text", "aria_label", "title")).strip()


def _is_opener(button: dict[str, Any]) -> bool:
    name = _name(button)
    if not button.get("selector") or button.get("visible") is False or button.get("disabled") or button.get("in_menu"):
        return False
    if (button.get("table_row") or 0) > 1 or button.get("type") == "submit":
        return False  # the first row stands for all; a submit button sends its form
    if _ACTS_RE.search(name):
        return False
    return bool(_OPENS_RE.search(name)) or button.get("role") == "tab"


def openers_of(dom: dict[str, Any]) -> list[dict[str, Any]]:
    """The buttons of a page that only open something, at most MAX_OPENERS, each name once."""
    found: list[dict[str, Any]] = []
    names: set[str] = set()
    for button in dom.get("buttons") or []:
        if isinstance(button, dict) and _is_opener(button):
            name = _name(button).lower()
            if name not in names:
                names.add(name)
                found.append(button)
    return found[:MAX_OPENERS]


def _all_fields(dom: dict[str, Any]) -> list[dict[str, Any]]:
    fields = [f for form in dom.get("forms") or [] for f in form.get("fields") or []]
    return [f for f in [*fields, *(dom.get("standalone_inputs") or [])] if isinstance(f, dict)]


def _shown(items: list[dict[str, Any]]) -> set[str]:
    return {str(i["selector"]) for i in items if i.get("selector") and i.get("visible") is not False}


def has_hidden_fields(dom: dict[str, Any]) -> bool:
    return any(f.get("visible") is False and f.get("type") not in ("hidden",) and not f.get("in_menu") for f in _all_fields(dom))


def explore_panels(page: Page, url: str, dom: dict[str, Any], *, timeout_ms: int = 15000) -> list[dict[str, Any]]:
    """Open each panel of the page and return what it shows: [{"opened_by": {...}, "fields": [...], "buttons": [...]}].

    `dom` is what _DOM_INSPECTION_SCRIPT returned for the page as it loaded. The page is left as it loaded.
    """
    openers = openers_of(dom)
    if not openers or not has_hidden_fields(dom):
        return []
    shown_fields, shown_buttons = _shown(_all_fields(dom)), _shown(dom.get("buttons") or [])
    blocked: list[str] = []

    def guard(route: Any) -> None:
        if route.request.method.upper() in _READ_ONLY_METHODS:
            route.fallback()
        else:
            blocked.append(route.request.method)
            route.abort()

    def close_popup(popup: Any) -> None:
        try:
            popup.close()
        except PlaywrightError:
            pass

    def dismiss(dialog: Any) -> None:
        try:
            dialog.dismiss()  # "Are you sure?": no
        except PlaywrightError:
            pass

    panels: list[dict[str, Any]] = []
    started = time.monotonic()
    page.route("**/*", guard)
    page.on("popup", close_popup)
    page.on("dialog", dismiss)
    try:
        for opener in openers:
            if time.monotonic() - started > TIME_BUDGET_S:
                break
            try:
                page.locator(str(opener["selector"])).first.click(timeout=2000)
                page.wait_for_timeout(500)
                if page.url.split("#")[0] != url.split("#")[0]:
                    raise _LeftPage()
                after = page.evaluate(_DOM_INSPECTION_SCRIPT)
            except (_LeftPage, PlaywrightError):
                _reopen(page, url, timeout_ms)
                continue
            new_fields = [f for f in _all_fields(after) if f.get("selector") and f.get("visible") is not False
                          and f["selector"] not in shown_fields and f.get("type") != "hidden"]
            new_buttons = [b for b in after.get("buttons") or [] if isinstance(b, dict) and b.get("selector")
                           and b.get("visible") is not False and b["selector"] not in shown_buttons]
            if new_fields:
                panels.append({
                    "opened_by": {"selector": opener["selector"], "text": _name(opener)[:80]},
                    "fields": new_fields,
                    "buttons": new_buttons[:20],
                })
            _reopen(page, url, timeout_ms)  # the next panel starts from the page as it loaded
    finally:
        for name, handler in (("popup", close_popup), ("dialog", dismiss)):
            try:
                page.remove_listener(name, handler)
            except (KeyError, ValueError, PlaywrightError):
                pass
        try:
            page.unroute("**/*", guard)
        except PlaywrightError:
            pass
    if blocked:
        logger.info("Looking inside %s, %d request(s) that could change data were stopped", url, len(blocked))
    return panels


class _LeftPage(Exception):
    pass


def _reopen(page: Page, url: str, timeout_ms: int) -> None:
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        page.wait_for_timeout(300)
    except PlaywrightError:
        pass


def mark_opened_fields(elements: dict[str, Any], panels: list[dict[str, Any]]) -> None:
    """Note on each hidden field and button of the page which button shows it (`opened_by`)."""
    opened: dict[str, dict[str, Any]] = {}
    for panel in panels:
        for item in [*panel["fields"], *panel["buttons"]]:
            opened.setdefault(str(item["selector"]), panel["opened_by"])
    known: set[str] = set()
    for item in [*_all_fields(elements), *(elements.get("buttons") or [])]:
        if isinstance(item, dict):
            known.add(str(item.get("selector")))
            if item.get("visible") is False and str(item.get("selector")) in opened:
                item["opened_by"] = opened[str(item["selector"])]
    # A pop-up that the website builds only when it opens: its fields were not on the page before.
    for panel in panels:
        for key, items in (("standalone_inputs", panel["fields"]), ("buttons", panel["buttons"])):
            for item in items:
                if str(item["selector"]) not in known:
                    known.add(str(item["selector"]))
                    elements.setdefault(key, []).append({**item, "visible": False, "opened_by": panel["opened_by"]})
    elements["panels"] = [
        {"opened_by": p["opened_by"], "field_count": len(p["fields"]), "button_count": len(p["buttons"])} for p in panels
    ]
