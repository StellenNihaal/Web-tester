"""A failed browser test says in plain words what happened and where the fault probably is."""
import pytest

from app.models.execution import TestResult as ResultRow
from app.models.test_case import TestCase as CaseRow
from app.services.failure_explanation import explain_failure

OPEN = {"action": "navigate", "url": "/settings"}
TYPE = {"action": "fill", "selector": "#title", "target_description": "Title field", "value": "QA Title"}
SAVE = {"action": "click", "selector": "#save", "target_description": "Save button"}


def explain(steps: list[dict], code: str = "assertion_failed", message: str = "", module: str = "frontend", **result):
    """The last step is the one that did not work."""
    states = [{"action": s["action"], "status": "passed"} for s in steps]
    states[-1]["status"] = "failed"
    snapshot = {"error_code": code, "page_url": "https://x.test/settings?tab=1", "step_results": states}
    row = ResultRow(status="failed", error_description=message, response_snapshot=snapshot, **result)
    return explain_failure(row, CaseRow(module_type=module, structured_definition={"steps": steps}))


def test_missing_text_depends_on_what_was_done_before() -> None:
    check = {"action": "assert_text", "selector": "body", "expected_text": "QA Title"}
    assert explain([OPEN, check]).startswith("Step 2 of 2: The text “QA Title” was not shown on the page /settings.")
    assert "run the test again" in explain([OPEN, TYPE, check])
    assert "mistake in the test" in explain([OPEN, TYPE, SAVE, check])


def test_wrong_page_after_a_click() -> None:
    check = {"action": "assert_url", "url": "/staff"}
    text = explain([OPEN, SAVE, check])
    assert "After clicking the Save button, the page /staff should have opened, but /settings was shown." in text
    assert "Either the website" in text

    blind = {**SAVE, "selector": "div:nth-of-type(1) > button:nth-of-type(1)"}
    assert "probably clicked the wrong one" in explain([OPEN, blind, check])


@pytest.mark.parametrize(
    ("code", "part"),
    [
        ("element_not_found", "The Save button was not on the page."),
        ("multiple_matching_elements", "several items that fit the description of the Save button"),
        ("captcha_intervention_required", "CAPTCHA"),
        ("navigation_timeout", "took too long"),
        ("something_new", "stopped before it could finish"),
    ],
)
def test_every_kind_of_error_has_a_sentence(code: str, part: str) -> None:
    text = explain([OPEN, SAVE], code, "Locator.click: Timeout 5000ms exceeded #save")
    assert part in text and "Locator" not in text and "#save" not in text


def test_browser_notes_are_told_apart_from_script_errors() -> None:
    def console(message: str) -> list[dict]:
        return [{"relevance": "blocking_app_error", "message": message}]

    code = "application_javascript_error"
    notice = console("The directive 'x' is ignored when delivered in a report-only policy.")
    assert "The website is fine" in explain([OPEN, SAVE], code, console_errors=notice)
    assert "“TypeError: a is undefined”" in explain([OPEN, SAVE], code, console_errors=console("TypeError: a is undefined"))


def test_secrets_passed_tests_and_backend_tests() -> None:
    check = {"action": "assert_text", "selector": "body", "expected_text": "password=Hunter2Secret"}
    assert "Hunter2Secret" not in explain([OPEN, check])
    assert explain([OPEN, SAVE], module="backend") is None
    assert explain_failure(ResultRow(status="passed"), CaseRow(module_type="frontend", structured_definition={})) is None


def test_a_passed_test_tells_about_a_style_file_that_did_not_load() -> None:
    style = {"relevance": "page_asset_problem", "message": "Refused to apply style from 'https://x.test/app.css'"}
    row = ResultRow(status="passed", response_snapshot={}, console_errors=[style])
    said = explain_failure(row, CaseRow(module_type="frontend", structured_definition={"steps": []}))
    assert said.startswith("All checks passed. Note for the developers") and "app.css" in said


def test_a_part_hidden_for_the_login_is_not_called_a_mistake_in_the_test() -> None:
    tab = {"action": "click", "selector": "#btn-roles-tab", "target_description": "Roles tab button"}
    message = ("Element '#btn-roles-tab' exists in DOM but is not visible on 'https://x.test/users' within 15000ms. "
               "The part of the page around it stays hidden for the login used: it is probably shown only to accounts "
               "with more rights (such as an admin), or only after another step. This is not a bug in the website.")
    text = explain([OPEN, tab], code="element_hidden", message=message)
    assert "the website keeps it hidden for the login used" in text and "mistake in the test" not in text
    assert "mistake in the test" in explain([OPEN, tab], code="element_hidden", message="Element '#x' is not visible.")


def test_a_page_that_sends_the_browser_on_says_where_to() -> None:
    text = explain([{"action": "navigate", "url": "/forgot-password"}, {"action": "assert_title", "expected_text": "Shop"}])
    assert "opened /forgot-password, but the website sent it on to /settings" in text and "login state" in text


@pytest.mark.parametrize(
    ("message", "part"),
    [
        ("Navigation to 'https://x.test/a' was answered with HTTP 500.", "The page /a does not open"),
        ("Navigation to 'https://x.test/a' returned unsuccessful HTTP 500.", "problem in the website"),  # an older result
        ("Server 5xx network errors detected: https://x.test/a answered 500", "(HTTP 500) at /a."),
        ("Navigation to 'https://x.test/a' returned unsuccessful HTTP 404.", "does not exist on the website (HTTP 404)"),
    ],
)
def test_an_answer_with_an_error_names_the_page(message: str, part: str) -> None:
    assert part in explain([OPEN], "server_error", message)
