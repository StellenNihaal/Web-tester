"""Decides whether a frontend test changes data on the website under test, without asking the AI.

A destructive test needs the user's confirmation before it runs and never runs on production.
The AI marks tests too; these fixed rules catch the ones it misses. A choice the user made by hand
(``destructive_set_by: "user"`` in the structured definition) always wins over both.
"""

from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any, Iterable

from app.services.setting_tests import _REFUSED_RE, saves_data

# A click on one of these deletes, pays, or closes something.
DELETES_RE = re.compile(
    r"(?<![a-z])(delete|remove|deactivate|destroy|purchase|checkout|pay now|place order"
    r"|cancel[\s_-]*(my[\s_-]*)?(subscription|plan|account|booking|appointment|order)|close[\s_-]*account)(?![a-z])",
    re.IGNORECASE,
)
# A click on one of these changes something at once, without a form to fill in.
ACTS_RE = re.compile(
    r"(?<![a-z])(next[\s_-]*call|call[\s_-]*next|recall|re-?call|serve|no[\s_-]*show|transfer|mark[\s_-]*as"
    r"|approve|reject|archive|unarchive|disable|enable[\s_-]*all|block|unblock|suspend|revoke|ban"
    r"|publish|unpublish|resend|send[\s_-]*(invite|invitation|test|message|sms|e-?mail|notification|reminder)"
    r"|reset[\s_-]*(password|settings|to[\s_-]*defaults?)|restore[\s_-]*defaults?|log[\s_-]*out[\s_-]*(of[\s_-]*)?(all|other)"
    r"|end[\s_-]*(session|break|shift)|start[\s_-]*(break|shift)|close[\s_-]*counter|check[\s_-]*in|check[\s_-]*out)(?![a-z])",
    re.IGNORECASE,
)
# Fields of the signed-in account itself. A password field in a "create staff member" form is not one.
_OWN_LOGIN_FIELD_RE = re.compile(
    r"(current|old|existing|new)[\s_-]*(password|e-?mail)|change[\s_-]*(password|e-?mail)", re.IGNORECASE
)
_OWN_LOGIN_PAGE_RE = re.compile(
    r"(change|update|reset)[\s_-]*password|/profile|/my[\s_-]*account|/account(/|$)|/security", re.IGNORECASE
)
_CLICKS = ("click", "double_click", "press", "check", "uncheck", "toggle")
_TYPES = ("fill", "type", "clear")


def _target(step: Any) -> str:
    keys = ("selector", "text", "name", "accessible_name", "label", "test_id", "target_description")
    words = " ".join(str(getattr(step, k, None) or "") for k in keys).strip()
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", words)  # bulkDeleteBtn, deleteStaff(4)


def _routes(target_route: str | None, steps: Iterable[Any]) -> list[str]:
    routes = [target_route or ""]
    routes += [str(getattr(s, "url", "") or "") for s in steps if getattr(s, "action", None) == "navigate"]
    return routes


def destructive_reason(title: str, steps: list[Any], session: str | None, target_route: str | None = None) -> str | None:
    """Why the test changes data on the website, in plain words, or None when it only looks."""
    title = title or ""
    keys = ("action", "selector", "text", "name", "accessible_name", "label", "test_id", "target_description", "value", "url")
    steps = [SimpleNamespace(**{k: getattr(s, k, None) for k in keys}) for s in steps]  # a step may leave fields out
    for step in steps:
        action = getattr(step, "action", None)
        target = _target(step)
        if action in _CLICKS:
            found = DELETES_RE.search(target) or ACTS_RE.search(target)
            if found:
                return f'It clicks "{found.group(0).strip()}", which changes data at once.'
        if action in _TYPES and "{{AUTH_" not in str(getattr(step, "value", "") or ""):
            own_page = session == "authenticated" and any(_OWN_LOGIN_PAGE_RE.search(r) for r in _routes(target_route, steps))
            if _OWN_LOGIN_FIELD_RE.search(target) or (own_page and re.search(r"password|e-?mail", target, re.I)):
                return "It changes the password or email address of the account it is signed in with."
    if saves_data(title, steps):
        return "It fills in a form and sends it, so the website saves something."
    return None


def refused_by_design(title: str) -> bool:
    """A test of input the website must refuse (empty name, passwords do not match)."""
    return bool(_REFUSED_RE.search(title or ""))
