"""Says in plain words why a browser test did not pass: what happened, and where the fault probably is.

Built from the saved result, so it also works for results of earlier runs.
"""
import re
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy.orm import Session

from app.models.execution import TestResult
from app.models.test_case import TestCase
from app.schemas.execution import TestResultResponse
from app.security.redaction import redact_sensitive_data
from app.services.result_review import EMPTY_CHECKS

_IN_TEST = "This is most likely a mistake in the test, not in the website."
_IN_SITE = "This looks like a problem in the website."
_EITHER = "Either the website did not do what it should, or the test expects the wrong thing. The video and the pictures show which."
_FOR_DEVELOPERS = " The developers find the reason in the error log of the server."
_IN_SETUP = "This says nothing about the website. Run the test again."

_BY_CODE = {
    "element_not_found": ("{It} was not on the page.", "The page may have changed since the last crawl. Crawl again and generate new tests."),
    "element_hidden": ("{It} is part of the page but was not visible, so it could not be used.", "It may open only after another step that the test leaves out. " + _IN_TEST),
    "element_disabled": ("{It} was greyed out, so it could not be used.", "A required field may be empty. " + _IN_TEST),
    "element_covered": ("Something else on the page, such as a pop-up, was in front of {it}.", _EITHER),
    "multiple_matching_elements": ("The page has several items that fit the description of {it}, so the test could not tell which one to use.", _IN_TEST),
    "captcha_intervention_required": ("The page asked to prove that a person is using it (CAPTCHA). The tool never gets around that.", "Test this page by hand."),
    "authentication_required": ("The website did not let the test in: a login is needed or is not valid any more.", "Check the saved login of the project."),
    "navigation_timeout": ("The page took too long to open.", "The website may be slow or down at the moment. Run the test again."),
    "network_failure": ("The website could not be reached.", "The website or the internet connection may be down. Run the test again."),
    "third_party_resource_failure": ("A service from another company that the page uses did not work.", "The website itself may be fine."),
    "browser_infrastructure_failure": ("The test browser stopped working.", _IN_SETUP),
    "test_definition_error": ("The test could not be carried out the way it is written.", _IN_TEST),
}


def _clean(value: Any, limit: int = 80) -> str:
    text = " ".join(str(redact_sensitive_data(str(value or ""))).split()).replace("{{UNIQUE}}", "(new number)")
    return text if len(text) <= limit else f"{text[:limit].rstrip()}…"


def _item(step: dict[str, Any]) -> str:
    """What a user would call the thing that a step works with."""
    described = _clean(step.get("target_description"))
    if described:
        return described if re.match(r"(?i)(the|a|an)\s", described) else f"the {described}"
    name = next((step[k] for k in ("accessible_name", "name", "label", "placeholder", "text") if step.get(k)), None)
    return f"“{_clean(name)}”" if name else "an item that the test needs"


def _path(url: Any) -> str:
    parts = urlsplit(str(url or ""))
    return _clean(parts.path or "/")


def describe_step(step: dict[str, Any]) -> str:
    """One step of a test in plain words. What is typed is not told: it may be a password."""
    action, url = str(step.get("action") or ""), step.get("url") or step.get("target")
    if not action and step.get("method"):
        return f"Send {_clean(step['method'])} {_clean(step.get('path') or step.get('url') or '/', 160)}"
    code = re.search(r"""(?:name|id|placeholder|aria-label|title)[*^$~|]?=["']?([^"'\]]+)|#([\w-]+)""", str(step.get("selector") or ""))
    item = _item(step)
    if item == "an item that the test needs":
        item = f"“{_clean(re.sub(r'[_.-]+', ' ', code[1] or code[2]))}”" if code else "an item on the page"
    page = f"the page {_path(url)}" if url else "the page"
    expected = _clean(step.get("expected_text") or step.get("expected_pattern") or "")
    said = f" “{expected}”" if expected else " the expected text"
    words = {
        "navigate": f"Open {page}", "click": f"Click {item}", "double_click": f"Double-click {item}", "fill": f"Fill in {item}", "type": f"Fill in {item}",
        "clear": f"Clear {item}", "select": f"Choose in {item}", "select_option": f"Choose in {item}", "check": f"Tick {item}", "uncheck": f"Untick {item}",
        "toggle": f"Change {item}", "hover": f"Move the mouse over {item}", "press": "Press a key", "scroll": "Scroll down the page", "upload_file": f"Upload a file in {item}",
        "download_file": f"Download the file from {item}", "screenshot": "Take a picture of the page", "restore_value": f"Put back the old setting of {item}",
        "wait_for_text": f"Wait until the page shows{said}", "wait_for_url": f"Wait until {page} opens", "wait_for_selector": f"Wait until {item} appears", "wait_for_element": f"Wait until {item} appears",
        "assert_visible": f"Check that {item} is shown", "assert_hidden": f"Check that {item} is not shown", "assert_text": f"Check that the page shows{said}",
        "assert_url": f"Check that {page} is open", "assert_title": f"Check that the browser tab says{said}", "assert_enabled": f"Check that {item} can be used",
        "assert_disabled": f"Check that {item} cannot be used", "assert_checked": f"Check that {item} is ticked", "check_responsive": "Check the page on a small screen",
    }
    return words.get(action) or _capital(action.replace("_", " ")) or "Step"


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def _found_only_by_position(step: dict[str, Any]) -> bool:
    selector = str(step.get("selector") or "")
    return "nth-of-type" in selector and not re.search(r"[#\[]|has-text", selector)


def _failed_check(step: dict[str, Any], earlier: list[dict[str, Any]], page_url: Any, message: str,
                  said: list[str] | None = None) -> tuple[str, str]:
    """`said`: the messages that the website showed after the last click."""
    action = step.get("action")
    opened = next((s for s in reversed(earlier) if s.get("action") == "navigate"), None)
    acted = any(s.get("action") in ("click", "press", "double_click") for s in earlier)
    if action in ("assert_url", "assert_title") and opened and page_url and not acted and _path(opened.get("url")) != _path(page_url):
        return (
            f"The test opened {_path(opened.get('url'))}, but the website sent it on to {_path(page_url)}.",
            "Websites do this when a page is only for visitors who are not logged in, or only for those who are. "
            "If that is so here, the website is right and the test started with the wrong login state.",
        )
    expected = _clean(step.get("expected_text") or step.get("value"))
    last_click = next((s for s in reversed(earlier) if s.get("action") in ("click", "press", "double_click")), None)

    if action in ("assert_text", "wait_for_text"):
        typed = next((s for s in earlier if expected and _clean(s.get("value")) == expected), None)
        if typed is not None and last_click is None:
            return (
                f"The test typed “{expected}” in {_item(typed)}, but the tool only looked outside the field to find it.",
                "That was a mistake of the tool, not of the website. It now looks inside fields too, so run the test again.",
            )
        if typed is not None and said:
            return (
                f"“{expected}” was not shown on the page {_path(page_url)}. After clicking {_item(last_click)}, the website "
                f"said: “{_clean(said[0], 140)}”",
                "So it was probably not saved. If the test left out a field that must be filled in, the test is wrong, not the website.",
            )
        if typed is not None and any(s.get("action") == "navigate" for s in earlier[earlier.index(last_click):]):
            return (
                f"“{expected}” was not shown on the page {_path(page_url)} after {_item(last_click)} was clicked, "
                "so it was probably not saved.",
                "Either the website did not save it, or the test left out a field that must be filled in. The video shows which.",
            )
        if typed is not None:
            return (
                f"The test typed “{expected}” in {_item(typed)} and then looked for it in the text of the page. "
                "The text inside a field does not count as text of the page, so it was not found.",
                _IN_TEST,
            )
        return f"The text “{expected}” was not shown on the page {_path(page_url)}.", _EITHER
    if action in ("assert_url", "wait_for_url"):
        wanted, shown = _path(step.get("url") or step.get("expected_pattern") or step.get("value")), _path(page_url)
        if last_click is None:
            return f"The page {shown} was open, but {wanted} was expected.", _EITHER
        happened = f"After clicking {_item(last_click)}, the page {wanted} should have opened, but {shown} was shown."
        if _found_only_by_position(last_click):
            return (
                f"{happened} The test knows this button only by its position on the page, so it probably clicked the wrong one.",
                _IN_TEST,
            )
        return happened, _EITHER
    if action == "assert_title":
        actual = re.search(r"got '(.*)'", message, re.S)
        shown = f", but it says “{_clean(actual[1])}”" if actual else ""
        return f"The browser tab should say “{expected}”{shown}.", _EITHER
    item = _item(step)
    texts = {
        "assert_visible": f"{item} should be shown on the page, but it is not.",
        "assert_hidden": f"{item} should not be shown any more, but it still is.",
        "assert_enabled": f"{item} should be usable, but it is greyed out.",
        "assert_disabled": f"{item} should be greyed out, but it can be used.",
        "assert_checked": f"{item} should be ticked, but it is not.",
        "assert_value": (
            f"{item} was changed and saved, but the change was not there any more when the page was opened again."
            if last_click is not None
            else f"{item} did not keep the value that the test gave it."
        ),
        "assert_element_count": f"{item} should appear {_clean(step.get('expected_count'))} time(s), but the page shows a different number.",
        "assert_attribute": f"{item} does not have the setting that the test expects.",
        "check_responsive": "At phone size the page is wider than the screen, so a user has to scroll sideways.",
        "assert_http_response": "The website answered a request in a different way than expected.",
    }
    if action == "check_responsive":
        return texts[action], _IN_SITE
    return _capital(texts.get(str(action), "The page did not show what the test expects.")), _EITHER


_SERVER_ERROR_RE = re.compile(r"Navigation to '(\S+)' (?:returned unsuccessful|was answered with) HTTP (5\d\d)|(\S+) answered (5\d\d)")


def server_error(result: TestResult) -> tuple[str, str] | None:
    """Status and address when the website's server broke down, also for results saved as blocked by older versions."""
    found = _SERVER_ERROR_RE.search(str(result.error_description or ""))
    if found is None:
        return None
    return (found[2], _path(found[1])) if found[2] else (found[4], _path(found[3]))


def missing_page(result: TestResult) -> str | None:
    found = re.search(r"Navigation to '(\S+)' returned unsuccessful HTTP 404", str(result.error_description or ""))
    return _path(found[1]) if found else None


def _page_errors(result: TestResult, message: str) -> tuple[str, str]:
    from app.automation.telemetry import classify_console_error

    if message.lower().startswith("server 5xx"):
        broken = server_error(result)
        if broken:
            return f"The website's server answered with an internal error (HTTP {broken[0]}) at {broken[1]}.", _IN_SITE + _FOR_DEVELOPERS
        return "All steps worked, but the website's server reported an error of its own in the background.", _IN_SITE
    errors = [e for e in result.console_errors or [] if isinstance(e, dict) and e.get("relevance") == "blocking_app_error"]
    real = [
        e
        for e in errors
        if classify_console_error(str(e.get("message") or ""), is_pageerror=bool(e.get("is_pageerror")))["relevance"]
        == "blocking_app_error"
    ]
    if errors and not real:
        return (
            "All steps worked. The test failed only because of a harmless note from the browser.",
            "The website is fine. This no longer counts as a failure, so run the test again.",
        )
    detail = f": “{_clean(real[0].get('message'), 140)}”" if real else ""
    return f"The steps worked, but a script on the page has an error{detail}.", _IN_SITE + " Show this message to the developers."


def step_outcomes(steps: list[dict[str, Any]], snapshot: dict[str, Any]) -> list[str]:
    """What happened to each step of a test, or nothing when it was not recorded or the test was changed since."""
    states = [s for s in snapshot.get("step_results") or [] if isinstance(s, dict)]
    by_step: dict[int, list[str]] = {}
    for state in states:
        # A step's own assertions run as separate entries, e.g. "step 2 assertion 1".
        source = re.match(r"step (\d+)( assertion)?", str(state.get("source") or ""))
        if source is None:
            continue
        index = int(source[1]) - 1
        if index >= len(steps) or (not source[2] and steps[index].get("action") != state.get("action")):
            return []
        by_step.setdefault(index, []).append(str(state.get("status") or "not_run"))
    if len(by_step) != len(steps):
        return []
    worst = ("failed", "error", "not_run", "passed")
    return [next((w for w in worst if w in by_step[i]), "not_run") for i in range(len(steps))]


def step_notes(steps: list[dict[str, Any]], snapshot: dict[str, Any]) -> list[str]:
    """What the tool decided by itself during each step; nothing when no step has such a note."""
    notes = [""] * len(steps)
    for state in snapshot.get("step_results") or []:
        source = re.match(r"step (\d+)", str(state.get("source") or "")) if isinstance(state, dict) else None
        if source and state.get("notes") and int(source[1]) <= len(steps):
            index = int(source[1]) - 1
            notes[index] = " ".join([notes[index], *map(str, state["notes"])]).strip()
    return notes if any(notes) else []


def _went_on(states: list[dict[str, Any]], index: int) -> str:
    """What the steps after the problem did, when the test went on."""
    later = [s.get("status") for s in states[index + 1:]]
    if not any(s in ("passed", "failed", "error") for s in later):
        return ""
    worked, wrong = later.count("passed"), later.count("failed") + later.count("error")
    rest = f", {wrong} did not" if wrong else ""
    return f" The test went on after that: {worked} more step(s) worked{rest}."


def _ai_opinion(snapshot: dict[str, Any], status: str) -> str:
    review = snapshot.get("review") if isinstance(snapshot.get("review"), dict) else {}
    said, reason = review.get("goal_reached"), _clean(review.get("reason"), 300)
    if said == "yes" and status != "failed":
        return f" AI check: the goal of the test was reached. {reason}"
    if said == "no":
        return f" AI check: the goal of the test was not reached. {reason}"
    return ""


def _explain_warning(snapshot: dict[str, Any], steps: list[dict[str, Any]]) -> str | None:
    """Why a passed test still deserves a look."""
    if snapshot.get("functional_outcome") != "PASSED_WITH_WARNINGS":
        return None
    states = [s for s in snapshot.get("step_results") or [] if isinstance(s, dict)]
    wrong = [i for i, s in enumerate(states) if s.get("status") in ("failed", "error")]
    if snapshot.get("empty_checks"):
        return EMPTY_CHECKS + _ai_opinion(snapshot, "passed")
    text = "All checks passed."
    if wrong:
        step = steps[wrong[0]] if len(steps) == len(states) else {}
        name = f" ({_item(step)})" if step.get("target_description") else ""
        text = f"All checks passed, but step {wrong[0] + 1} of {len(states)}{name} could not be done."
    opinion = _ai_opinion(snapshot, "passed")
    return text + opinion if wrong or opinion else None


def _explain_style_problem(console_errors: Any) -> str | None:
    """A passed test on a page whose style file did not load: worth telling, not a failure."""
    for entry in console_errors or []:
        if isinstance(entry, dict) and entry.get("relevance") == "page_asset_problem":
            return (
                "All checks passed. Note for the developers: the website did not send one of its style files "
                f"properly, so the page may look wrong (“{_clean(entry.get('message'), 160)}”)."
            )
    return None


def explain_failure(result: TestResult, test_case: TestCase | None) -> str | None:
    """One short paragraph, or None for a test that simply passed and for a backend test."""
    if result.status not in ("passed", "failed", "error") or test_case is None or test_case.module_type != "frontend":
        return None
    snapshot = result.response_snapshot if isinstance(result.response_snapshot, dict) else {}
    if result.status == "passed":
        saved = test_case.structured_definition if isinstance(test_case.structured_definition, dict) else {}
        warning = _explain_warning(snapshot, [s for s in saved.get("steps") or [] if isinstance(s, dict)])
        return warning or _explain_style_problem(result.console_errors)
    definition = test_case.structured_definition if isinstance(test_case.structured_definition, dict) else {}
    steps = [s for s in definition.get("steps") or [] if isinstance(s, dict)]
    states = [s for s in snapshot.get("step_results") or [] if isinstance(s, dict)]
    wrong = [i for i, s in enumerate(states) if s.get("status") in ("failed", "error")]
    index = next((i for i in wrong if not states[i].get("minor")), wrong[0] if wrong else None)
    step = steps[index] if index is not None and index < len(steps) else None
    # The test may have been changed since this run.
    if step is not None and step.get("action") != states[index].get("action"):
        step = None

    said = next((s["page_messages"] for s in reversed(states[:index or 0]) if s.get("page_messages")), None)
    message = str(result.error_description or result.actual_result or "")
    code = str(snapshot.get("error_code") or "")
    if snapshot.get("empty_checks"):
        answer = next((s["page_messages"][0] for s in reversed(states) if s.get("page_messages")), None)
        happened = f"{f'The website answered: “{_clean(answer, 140)}” ' if answer else ''}{EMPTY_CHECKS}"
        meaning = "So this is no proof of a bug. Add a check of what should change on the page, or let the test be written again."
    elif server_error(result) is not None and not message.lower().startswith("server 5xx"):
        status, path = server_error(result) or ("500", "/")
        happened, meaning = f"The page {path} does not open: the website's server answered with an internal error (HTTP {status}).", _IN_SITE + _FOR_DEVELOPERS
    elif missing_page(result):
        happened = f"The page {missing_page(result)} does not exist on the website (HTTP 404)."
        meaning = "Either it was removed or a link to it is broken. Explore the website again to bring the tests up to date."
    elif code == "application_javascript_error" or message.lower().startswith("server 5xx"):
        happened, meaning = _page_errors(result, message)
    elif code == "assertion_failed" and step is not None:
        happened, meaning = _failed_check(step, steps[:index], snapshot.get("page_url"), message, said)
    elif message.startswith("Not clicked on purpose"):
        names = re.search(r"called '(.*)'", message)
        happened = (
            f"The test wants to click {_item(step or {})}, but in that place there is now "
            f"“{_clean(names[1] if names else '')}”. That could delete, pay or sign out, so the tool did not click it."
        )
        meaning = "The page has probably changed. Crawl again and generate new tests."
    elif "allowed domains" in message:
        happened = "The test was stopped because the page led to a website that is not on the project's list of allowed domains."
        meaning = "If that website belongs to the project, add it to the list in the project."
    elif code == "element_hidden" and "hidden for the login used" in message:
        item = _item(step or {})
        happened = f"{_capital(item)} is on the page, but the website keeps it hidden for the login used."
        meaning = (
            "It is probably meant only for accounts with more rights, such as an admin. "
            "This is not a bug in the website. Run it with a login that may use it, or leave this test out."
        )
    elif code in _BY_CODE:
        happened, meaning = _BY_CODE[code]
        item = _item(step or {})
        happened = happened.replace("{It}", _capital(item)).replace("{it}", item)
    else:
        happened, meaning = "The test stopped before it could finish.", "The technical details below show the exact message."
    if snapshot.get("settings_put_back") is False:
        meaning += " The test could not put the old setting back, so please check it on the website."
    elif snapshot.get("settings_put_back"):
        meaning += " The old setting was put back."
    where = f"Step {index + 1} of {len(states)}: " if step is not None and index is not None else ""
    went_on = _went_on(states, index) if index is not None else ""
    return f"{where}{happened} {meaning}{went_on}{_ai_opinion(snapshot, result.status)}"


def result_responses(db: Session, results: list[TestResult]) -> list[TestResultResponse]:
    """Results as the API returns them, with the name of each test and the reason in plain words."""
    ids = {r.test_case_id for r in results}
    cases = {c.id: c for c in db.query(TestCase).filter(TestCase.id.in_(ids)).all()} if ids else {}
    responses = []
    for result in results:
        case = cases.get(result.test_case_id)
        response = TestResultResponse.model_validate(result)
        response.test_title = case.title if case else None
        response.explanation = explain_failure(result, case)
        if case is not None and case.module_type == "frontend":
            snapshot = result.response_snapshot if isinstance(result.response_snapshot, dict) else {}
            definition = case.structured_definition if isinstance(case.structured_definition, dict) else {}
            steps = [s for s in definition.get("steps") or [] if isinstance(s, dict)]
            response.with_warnings = result.status == "passed" and snapshot.get("functional_outcome") == "PASSED_WITH_WARNINGS"
            response.step_outcomes = step_outcomes(steps, snapshot)
            response.step_notes = step_notes(steps, snapshot)
            response.review = snapshot.get("review")
        responses.append(response)
    return responses
