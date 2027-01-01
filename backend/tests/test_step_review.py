"""A running test watches its own steps, goes on after a problem when it can, and asks whether the goal was reached.

The browser tests are live, like those in test_chunk11_7; only the AI is a stand-in.
"""
import json

import pytest

from app.automation.step_review import is_minor
from app.config import settings
from app.database.session import SessionLocal
from app.models.execution import TestResult
from app.services.failure_explanation import result_responses
from app.services.result_review import ResultReviewer, reviewed_outcome
from app.services.test_generator import GeminiClient
from test_chunk11_7_saved_browser_scenarios import (  # noqa: F401  (db, env and site are fixtures)
    PAGES,
    case,
    db,
    env,
    run,
    shows,
    site,
    step,
)

pytestmark = pytest.mark.usefixtures("require_test_database")


@pytest.fixture()
def ai(monkeypatch):
    """The AI answers what a test puts in `ai.answer`; `ai.asked` holds what it was told."""

    class Ai:
        answer: object = {"goal_reached": "unsure", "reason": "Nothing proves it.", "evidence": ""}
        asked: list = []

        def generate_json(self, system_prompt, user_prompt):
            self.asked.append(json.loads(user_prompt))
            if isinstance(self.answer, Exception):
                raise self.answer
            return json.dumps(self.answer)

    fake = Ai()
    fake.asked = []
    monkeypatch.setattr(settings, "AI_RESULT_REVIEW", True)
    monkeypatch.setattr(ResultReviewer, "_paused_until", 0.0)
    monkeypatch.setattr("app.services.test_generator.ai_is_configured", lambda: True)
    monkeypatch.setattr(GeminiClient, "generate_json", lambda self, s, u: fake.generate_json(s, u))
    return fake


def _said(result) -> tuple[str, bool]:
    with SessionLocal() as fresh:
        (response,) = result_responses(fresh, [fresh.get(TestResult, result.id)])
        return response.explanation or "", response.with_warnings


def _status(result) -> list[str]:
    return [s["status"] for s in result.steps]


def _contact(*steps, assertions):
    return case("FE-1", "form_testing", step(1, "navigate", "/contact"), *steps, assertions=assertions)


FILL = step(3, "fill", "#name", input_data={"value": "Ada"})
SEND = step(4, "click", "#send")
THANKS = [shows("Thanks Ada", "#result")]


def test_the_rest_of_the_test_runs_after_a_step_that_did_not_work(db, env, site):
    """The missing box is a real problem, so the test is not a pass, but everything after it was still tested."""
    _, results = run(db, env, site, "form_testing", _contact(step(2, "check", "#newsletter"), FILL, SEND, assertions=THANKS))
    result = results["FE-1"]
    assert _status(result) == ["passed", "error", "passed", "passed", "passed"]
    assert result.status == "error" and not result.bug and "#newsletter" in result.error
    assert site.log and result.steps[1]["screenshot"] == "failure"
    text, _ = _said(result)
    assert text.startswith("Step 2 of 5") and "3 more step(s) worked" in text


def test_a_step_that_only_looks_around_does_not_spoil_the_test(db, env, site):
    _, results = run(db, env, site, "form_testing", _contact(step(2, "hover", "#tooltip"), FILL, SEND, assertions=THANKS))
    result = results["FE-1"]
    assert _status(result) == ["passed", "error", "passed", "passed", "passed"]
    assert result.status == "passed" and not result.bug
    text, warned = _said(result)
    assert warned and "step 2 of 5" in text


@pytest.mark.parametrize(
    "name,code,minor",
    [
        ("Accept cookies button", "element_not_found", True),
        ("Close welcome pop-up", "element_hidden", True),
        ("Close welcome pop-up", "element_covered", False),
        ("Close account button", "element_not_found", False),
        ("Save button", "element_not_found", False),
        ("Accept terms checkbox", "element_not_found", False),
    ],
)
def test_only_a_pop_up_that_did_not_come_may_be_missing(name, code, minor):
    assert is_minor({"action": "click", "target_description": name}, code) is minor


def test_a_failed_check_is_still_a_failure_after_the_rest_worked(db, env, site):
    _, results = run(
        db, env, site, "form_testing", _contact(FILL, SEND, assertions=[shows("Goodbye", "#result"), shows("Contact")])
    )
    result = results["FE-1"]
    assert _status(result)[-2:] == ["failed", "passed"]
    assert result.status == "failed" and result.bug and "Goodbye" in result.error


def test_it_does_not_go_on_where_the_next_step_has_nothing_to_work_with(db, env, site):
    _, results = run(
        db, env, site, "form_testing",
        _contact(step(2, "click", "#open-form"), step(3, "fill", "#in-the-form", input_data={"value": "x"}), assertions=THANKS),
    )
    assert _status(results["FE-1"]) == ["passed", "error", "not_run", "not_run"]


def test_nothing_is_deleted_after_a_check_failed(db, env, site, monkeypatch):
    monkeypatch.setitem(
        PAGES, "/contact", PAGES["/contact"] + "<button id='delete-user' onclick=\"fetch('/log',{method:'POST',body:'DELETED'})\">Delete</button>"
    )
    wrong = step(1, "navigate", "/contact", assertions=[shows("Old user")])
    _, results = run(db, env, site, "form_testing", case("FE-1", "form_testing", wrong, step(2, "click", "#delete-user"), assertions=THANKS))
    assert "DELETED" not in site.log
    assert _status(results["FE-1"])[-2:] == ["not_run", "not_run"]


def test_a_field_that_was_emptied_is_filled_in_again_and_a_dead_button_is_noticed(db, env, site, monkeypatch):
    monkeypatch.setitem(PAGES, "/contact", """<h1>Contact</h1><input id="name"><button id="send">Send</button><script>
        let first = true; const f = document.getElementById('name');
        f.addEventListener('input', () => { if (first) { first = false; f.value = ''; } });</script>""")
    _, results = run(
        db, env, site, "form_testing",
        _contact(FILL, SEND, assertions=[{"action": "assert_value", "selector": "#name", "value": "Ada"}]),
    )
    result = results["FE-1"]
    assert "filled in again" in result.steps[1]["notes"][0]
    assert "Nothing changed" in result.steps[2]["notes"][0]


# --- Was it what the test was looking for? ---------------------------------------------------


def test_other_words_for_success_are_not_a_bug(db, env, site, ai):
    ai.answer = {"goal_reached": "yes", "reason": "The website thanked Ada.", "evidence": "Thanks Ada"}
    _, results = run(db, env, site, "form_testing", _contact(FILL, SEND, assertions=[shows("Message sent to Ada", "#result"), shows("Contact")]))
    result = results["FE-1"]
    if not any("Thanks Ada" in line for line in ai.asked[0]["at_the_end"].get("messages", []) + ai.asked[0]["at_the_end"]["lines_with_expected_words"]):
        pytest.fail(f"The AI was not told what the website said: {ai.asked[0]['at_the_end']}")
    assert result.status == "error" and not result.bug
    assert "the goal of the test was reached" in _said(result)[0]


_WITH_ERROR = PAGES["/contact"].replace('<p id="result"></p>', '<p id="result"></p><div class="alert">Sending failed, try again</div>')


def test_a_pass_with_an_error_on_the_page_gets_a_warning(db, env, site, ai, monkeypatch):
    monkeypatch.setitem(PAGES, "/contact", _WITH_ERROR)
    ai.answer = {"goal_reached": "no", "reason": "The page says sending failed.", "evidence": "Sending failed"}
    _, results = run(db, env, site, "form_testing", _contact(FILL, SEND, assertions=THANKS))
    assert results["FE-1"].status == "passed" and not results["FE-1"].bug
    text, warned = _said(results["FE-1"])
    assert warned and "was not reached" in text


def test_proof_that_is_not_on_the_page_does_not_count(db, env, site, ai):
    ai.answer = {"goal_reached": "yes", "reason": "It was saved.", "evidence": "Your message has been saved"}
    _, results = run(db, env, site, "form_testing", _contact(FILL, SEND, assertions=[shows("Goodbye", "#result")]))
    assert results["FE-1"].status == "failed" and results["FE-1"].bug
    assert results["FE-1"].snapshot["review"]["goal_reached"] == "unsure"


def test_a_clean_pass_does_not_use_an_ai_request(db, env, site, ai):
    _, results = run(db, env, site, "form_testing", _contact(FILL, SEND, assertions=THANKS))
    assert results["FE-1"].status == "passed" and ai.asked == []


def test_no_answer_from_the_ai_changes_nothing_and_it_is_not_asked_again(db, env, site, ai, monkeypatch):
    monkeypatch.setitem(PAGES, "/contact", _WITH_ERROR)
    ai.answer = RuntimeError("limit reached")
    second = case("FE-2", "form_testing", step(1, "navigate", "/contact"), assertions=[shows("Contact")])
    _, results = run(db, env, site, "form_testing", _contact(FILL, SEND, assertions=THANKS), second)
    assert {r.status for r in results.values()} == {"passed"} and len(ai.asked) == 1


def test_private_data_stays_here(ai):
    steps = [
        {"action": "fill", "selector": "#password", "value": "Geheim!99"},
        {"action": "fill", "selector": "#mail", "value": "ada@site.test"},
    ]
    facts = {"messages": ["Saved for ada@site.test, call +91 98765 43210"]}
    ResultReviewer().review(title="T", goal="Saved", steps=steps, states=[{"status": "passed"}] * 2, facts=facts)
    told = json.dumps(ai.asked)
    assert "Saved for [email]" in told
    assert not any(secret in told for secret in ("Geheim", "ada@site.test", "98765"))


def test_an_opinion_never_hides_a_script_error_or_a_missing_check():
    yes = {"goal_reached": "yes", "reason": "ok", "evidence": "ok"}
    steps = [{"action": "click"}, {"action": "assert_text"}]
    done, undone = [{"status": "error"}, {"status": "passed"}], [{"status": "error"}, {"status": "not_run"}]
    assert reviewed_outcome("failed", {"error_code": "application_javascript_error"}, steps, done, yes)[0] == "failed"
    assert reviewed_outcome("failed", {"error_code": "server_error"}, steps, done, yes)[0] == "failed"
    assert reviewed_outcome("error", {}, steps, undone, yes)[0] == "error"
    assert reviewed_outcome("error", {}, steps[:1], done[:1], yes)[0] == "error"
    assert reviewed_outcome("error", {}, steps, done, yes)[0] == "passed"


# --- Checks that were true before the test did anything ---------------------------------------

_CART = """<h1>Your cart</h1><p id="total">Total: 4.00 EUR</p><p>Coupon SAVE10 gives 10% off</p><input id="name">
    <button id="send">Apply</button><p id="result"></p><script>
    document.getElementById('send').addEventListener('click', () => { document.getElementById('result').textContent = 'SAVE10 applied'; });
    </script>"""
_COUPON = (step(3, "fill", "#name", input_data={"value": "SAVE10"}), SEND)


def _coupon_run(db, env, site, monkeypatch, *assertions):
    monkeypatch.setitem(PAGES, "/contact", _CART)
    return run(db, env, site, "form_testing", _contact(*_COUPON, assertions=list(assertions)))[1]["FE-1"]


def test_a_check_that_was_true_before_is_no_pass_when_nothing_really_changed(db, env, site, ai, monkeypatch):
    ai.answer = {"goal_reached": "no", "reason": "The total is still 4.00 EUR.", "evidence": "Total: 4.00 EUR"}
    result = _coupon_run(db, env, site, monkeypatch, shows("SAVE10", "body"))
    compared = ai.asked[0]["at_the_end"]["compared_with_before"]
    assert compared["new_on_the_page"] == ["SAVE10 applied"]
    assert "Total: 4.00 EUR" in compared["numbers_that_stayed_the_same"]
    assert result.status == "error" and not result.bug  # an opinion alone never makes a bug
    text, _ = _said(result)
    assert "already true before" in text and "still 4.00 EUR" in text


def test_such_a_check_counts_when_the_page_shows_that_it_worked(db, env, site, ai, monkeypatch):
    ai.answer = {"goal_reached": "yes", "reason": "The coupon was applied.", "evidence": "SAVE10 applied"}
    result = _coupon_run(db, env, site, monkeypatch, shows("SAVE10", "body"))
    assert result.status == "passed" and _said(result)[1] is False


def test_without_the_ai_such_a_check_is_a_pass_with_a_warning(db, env, site, ai, monkeypatch):
    monkeypatch.setattr(settings, "AI_RESULT_REVIEW", False)
    result = _coupon_run(db, env, site, monkeypatch, shows("SAVE10", "body"))
    text, warned = _said(result)
    assert result.status == "passed" and warned and "already true before" in text


def test_one_real_check_is_enough(db, env, site, ai, monkeypatch):
    result = _coupon_run(db, env, site, monkeypatch, shows("SAVE10", "body"), shows("SAVE10 applied", "body"))
    assert result.status == "passed" and ai.asked == []
