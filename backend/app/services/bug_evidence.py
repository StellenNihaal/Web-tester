"""When a failed browser test is a confirmed bug of the website.

A failed check alone proves nothing: the test may look in the wrong place, leave out a field or go on too early.
It becomes a possible bug. Confirmed needs proof that does not depend on the test being right, or a person who
looked at it and set the bug to "acknowledged".
"""
import re
from typing import Any
from urllib.parse import urlsplit

from app.models.execution import TestResult

_SAVED_RE = re.compile(r"\b(saved|updated|created|added)\b.{0,20}\bsuccess|\bsuccess\w*\b.{0,20}\b(saved|updated|created|added)\b", re.I)


def _dicts(values: Any) -> list[dict[str, Any]]:
    return [v for v in values or [] if isinstance(v, dict)]


def proof_of_bug(result: TestResult) -> str | None:
    """What shows that the website itself is at fault, in plain words; None when nothing does."""
    from app.automation.telemetry import classify_console_error

    if result.status != "failed":
        return None
    snapshot = result.response_snapshot if isinstance(result.response_snapshot, dict) else {}
    if str(snapshot.get("failure_category") or "").upper() == "INCONCLUSIVE":
        return None  # for example a script error although every step worked
    site = urlsplit(str(snapshot.get("page_url") or snapshot.get("final_url") or "")).hostname
    for answer in [*_dicts(snapshot.get("captured_responses")), *_dicts(result.network_errors)]:
        status = answer.get("status")
        host = urlsplit(str(answer.get("url") or "")).hostname  # None for an address such as /api/login
        own = answer.get("attribution") == "FIRST_PARTY" or (answer.get("url") and host in (None, site))
        if isinstance(status, int) and status >= 500 and own:
            return f"The website's server answered with an error ({status})."
    if str(result.error_description or "").lower().startswith("server 5xx"):
        return "The website's server answered with an error."
    for error in _dicts(result.console_errors):
        # Judged again, because older results were saved with stricter rules.
        if error.get("relevance") == "blocking_app_error" and error.get("source") == "first_party" and (
            classify_console_error(str(error.get("message") or ""), is_pageerror=bool(error.get("is_pageerror")))["relevance"]
            == "blocking_app_error"
        ):
            return "A script of the website stopped with an error."
    if snapshot.get("failed_action") == "check_responsive":
        return "At phone size the page is measurably wider than the screen."
    states = _dicts(snapshot.get("step_results"))
    failed = next((i for i, s in enumerate(states) if s.get("status") == "failed"), None)
    if failed is not None and states[failed].get("action") == "assert_value":
        said = [m for s in states[:failed] for m in s.get("page_messages") or []]
        if any(_SAVED_RE.search(str(m)) for m in said):
            return "The website said that it had saved the change, but the change was gone when the page was opened again."
    return None


def confirmation_of(bug: Any) -> str | None:
    """Why a bug counts as confirmed, or None while it is only a possible one."""
    if bug.status == "acknowledged":
        return "Confirmed by a person."
    if bug.module_type != "frontend":
        return "The server's answer did not match what the test requires."
    return proof_of_bug(bug.test_result) if bug.test_result is not None else None
