"""The causes of blocked and wrongly failed tests seen on a dashboard app, each fixed for good:

- a script error that the page has as soon as it opens failed every test of a form that worked;
- a list step with a value the list does not have ("vokrio") waited 15 seconds and blocked;
- a part of the page hidden for the login used blocked the test with a technical message, and the next tests
  were written for it again;
- the form's own button, renamed while the form was open, was swapped for a button behind the form.
"""

import pytest
from playwright.sync_api import sync_playwright

from app.automation.click_choice import find_by_name
from app.automation.frontend_executor import mark_page_load_errors
from app.automation.playwright_services import ActionExecutor, AssertionEngine, BlockedTestError
from app.schemas.test_generation import FrontendGeneratedCase
from app.services import site_lessons
from app.services.selector_grounding import unreachable_step, use_listed_choices

CAMPAIGN = """
<label for="provider">Provider</label>
<select id="provider"><option value="">Select provider</option><option value="bonvoice">Bonvoice Outbound</option>
  <option value="exotel">Exotel Click-to-Call</option></select>
<label for="assistant">Assistant</label><select id="assistant"><option value="">Select Assistant...</option></select>
<select id="late"><option value="">Loading...</option></select>
<script>setTimeout(() => document.querySelector('#late').add(new Option('Sales bot', '42')), 800)</script>
"""

PHONE = """
<button id="opener" onclick="document.querySelector('#modal').style.display='flex'">⊕ Create Phone Number</button>
<div id="modal" style="display:none;position:fixed;inset:0;background:rgba(0,0,0,.4);align-items:center;justify-content:center">
  <form onsubmit="return false" style="background:#fff;padding:20px">
    <input id="area"><button id="pn-submit" onclick="window.sent=1">Request Number</button>
  </form>
</div>
"""


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture
def page(browser):
    pg = browser.new_page()
    yield pg
    pg.close()


def _ctx() -> dict:
    return {"secret_map": {}, "action_timeout_ms": 3000, "timeout_ms": 3000, "element_timeout_ms": 3000,
            "remember": set(), "base_url": "https://app.example.com", "notes": []}


# --- a script error of the page itself -------------------------------------------------------------------------

def test_a_script_error_while_the_page_opens_does_not_fail_a_test_that_worked() -> None:
    on_load = {"message": "Cannot read properties of null (reading 'addEventListener')", "relevance": "blocking_app_error",
               "source": "first_party", "_ts": 10.5}
    after_click = {"message": "x is undefined", "relevance": "blocking_app_error", "source": "first_party", "_ts": 12.5}
    mark_page_load_errors([on_load, after_click], [[float("-inf"), 11.0]])
    assert on_load["on_page_load"] is True and after_click["on_page_load"] is False

    AssertionEngine.verify_post_run_checks({}, [on_load], [])  # no error: a separate problem of the page
    with pytest.raises(AssertionError, match="x is undefined"):
        AssertionEngine.verify_post_run_checks({}, [on_load, after_click], [])


def test_a_test_that_only_opens_pages_still_fails_on_their_script_errors() -> None:
    error = {"message": "boom", "relevance": "blocking_app_error", "_ts": 3.0}
    mark_page_load_errors([error], [[float("-inf"), None]])  # the test never did anything on the page
    assert error["on_page_load"] is False


# --- lists -------------------------------------------------------------------------------------------------------

def test_a_value_the_list_does_not_have_becomes_its_first_choice_with_a_note(page) -> None:
    page.set_content(CAMPAIGN)
    ctx = _ctx()
    ActionExecutor.select(page, {"action": "select", "selector": "#provider", "value": "vokrio",
                                 "target_description": "Provider dropdown"}, ctx)
    assert page.input_value("#provider") == "bonvoice"
    assert ctx["notes"] == ['The Provider dropdown has no "vokrio", so the test chose "Bonvoice Outbound", its first choice.']

    ActionExecutor.select(page, {"action": "select", "selector": "#provider", "value": "exotel click-to-call"}, ctx)
    assert page.input_value("#provider") == "exotel"  # the shown name, in other letters


def test_a_list_filled_after_the_page_opens_is_waited_for(page) -> None:
    page.set_content(CAMPAIGN)
    ActionExecutor.select(page, {"action": "select", "selector": "#late", "value": "Sales bot"}, _ctx())
    assert page.input_value("#late") == "42"


def test_an_empty_list_blocks_the_test_with_a_plain_reason(page) -> None:
    page.set_content(CAMPAIGN)
    with pytest.raises(BlockedTestError, match="The Assistant dropdown has nothing to choose from for this login"):
        ActionExecutor.select(page, {"action": "select", "selector": "#assistant", "value": "1",
                                     "target_description": "Assistant dropdown"}, _ctx())


# --- the form's own button --------------------------------------------------------------------------------------

def test_a_button_behind_an_open_form_is_never_used_in_place_of_the_forms_button(page) -> None:
    page.set_content(PHONE)
    assert find_by_name(page, "Create button") is not None  # nothing open yet: the page's button fits
    page.click("#opener")
    assert find_by_name(page, "Create button") is None  # now covered by the form

    ActionExecutor.click(page, {"action": "click", "selector": "#pn-submit", "target_description": "Create button"}, _ctx())
    assert page.evaluate("window.sent") == 1


# --- when the tests are written ---------------------------------------------------------------------------------

class _Page:
    def __init__(self, **elements):
        self.interactive_elements = elements


def _case(steps: list[dict]) -> FrontendGeneratedCase:
    return FrontendGeneratedCase.model_validate({
        "test_case_id": "FE-001", "title": "Create a user", "description": "Adds a user", "category": "functional",
        "priority": "P1", "severity": "high", "target_route": "/dashboard/users", "expected_result": "Listed",
        "steps": steps,
    })


def test_a_made_up_list_value_is_replaced_when_the_tests_are_written() -> None:
    pages = {"/dashboard/users": _Page(standalone_inputs=[{"selector": "#provider", "tag": "select", "options": [
        {"value": "", "text": "Select provider"}, {"value": "bonvoice", "text": "Bonvoice Outbound"}]}])}
    case = _case([{"action": "navigate", "url": "/dashboard/users"},
                  {"action": "select", "selector": "#provider", "value": "vokrio", "target_description": "Provider"}])
    assert use_listed_choices(case, pages, lambda r: r).steps[1].value == "Bonvoice Outbound"
    kept = _case([{"action": "select", "selector": "#provider", "value": "bonvoice", "target_description": "Provider"}])
    assert use_listed_choices(kept, pages, lambda r: r) is kept


def test_a_test_of_a_part_hidden_for_the_login_is_not_kept() -> None:
    pages = {"/dashboard/users": _Page(buttons=[
        {"selector": "#btn-create-user", "text": "+ Create User", "visible": False},
        {"selector": "#tab", "text": "Users"},
    ])}
    hidden = _case([{"action": "navigate", "url": "/dashboard/users"},
                    {"action": "click", "selector": "#btn-create-user", "target_description": "Create User button"}])
    assert "Create User button" in unreachable_step(hidden, pages, lambda r: r)
    after_a_click = _case([{"action": "navigate", "url": "/dashboard/users"},
                           {"action": "click", "selector": "#tab", "target_description": "Users tab"},
                           {"action": "click", "selector": "#btn-create-user", "target_description": "Create User button"}])
    assert unreachable_step(after_a_click, pages, lambda r: r) is None


def test_the_next_tests_learn_what_was_hidden_and_what_a_list_holds() -> None:
    hidden = ("Element '#btn-roles-tab' exists in DOM but is not visible on 'https://app.example.com/dashboard/users' "
              "within 15000ms (hidden by ancestor 'div#users-management-view': display=none, visibility=visible).")
    m = site_lessons._HIDDEN_RE.search(hidden)
    assert m["selector"] == "#btn-roles-tab" and m["area"] == "div#users-management-view"
    m = site_lessons._LIST_RE.search('The Provider dropdown has no "vokrio", so the test chose "Bonvoice Outbound", its first choice.')
    assert (m["name"], m["wanted"], m["chosen"]) == ("Provider dropdown", "vokrio", "Bonvoice Outbound")


# --- progress of a run ------------------------------------------------------------------------------------------

def test_a_run_shows_how_many_of_its_tests_have_ended() -> None:
    from app.workers.jobs_worker import _short_title, run_progress

    assert [run_progress(d, 10) for d in (0, 1, 5, 10)] == [5, 14, 52, 99]
    assert run_progress(0, 0) == 5
    assert _short_title("[FE-040] Create a new role under Roles tab") == "Create a new role under Roles tab"
