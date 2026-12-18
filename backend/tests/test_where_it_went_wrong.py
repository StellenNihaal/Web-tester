"""Confirmation pop-ups, text that a button adds to a field, and the red box that shows where a test went wrong."""

import pytest
from playwright.sync_api import sync_playwright

from app.automation.confirm_dialogs import answer_confirmation
from app.automation.frontend_executor import _mark_problem, _unmark_problem
from app.automation.playwright_services import ActionExecutor, AssertionEngine, BlockedTestError

# Like SweetAlert: switching the setting asks first, and only "Yes" changes it.
ASKS = """
<label><input id="allow" type="checkbox"> Allow customers to reschedule</label><p id="state">off</p>
<script>
  document.getElementById('allow').addEventListener('click', (e) => {
    e.preventDefault();
    const box = document.createElement('div');
    box.className = 'swal2-popup';
    box.innerHTML = '<h2 class="swal2-title">Are you sure?</h2><button class="swal2-confirm">Yes, change it</button>'
      + '<button class="swal2-cancel">Cancel</button>';
    document.body.appendChild(box);
    box.querySelector('.swal2-confirm').onclick = () => {
      document.getElementById('allow').checked = !document.getElementById('allow').checked;
      document.getElementById('state').textContent = document.getElementById('allow').checked ? 'on' : 'off';
      box.remove();
    };
    box.querySelector('.swal2-cancel').onclick = () => box.remove();
  });
</script>
"""

TEMPLATE = """
<textarea id="body"></textarea>
<button id="append" onclick="document.getElementById('body').value += ' {{customer_name}}'">Append variable</button>
"""


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        yield browser.new_page()
        browser.close()


def _ctx(**extra):
    return {"secret_map": {}, "action_timeout_ms": 3000, "timeout_ms": 3000, "element_timeout_ms": 3000,
            "remember": set(), "base_url": "https://app.example.com", **extra}


def test_a_test_that_may_change_data_answers_yes(page) -> None:
    page.set_content(ASKS)
    ctx = _ctx(may_change_data=True)
    ActionExecutor.toggle(page, {"action": "toggle", "selector": "#allow"}, ctx)
    assert page.text_content("#state") == "on"
    assert page.locator(".swal2-popup").count() == 0
    assert ctx["notes"] == ["The website asked “Are you sure?”. The tool answered “Yes, change it”."]


def test_a_test_that_may_not_change_data_answers_no_and_stops(page) -> None:
    page.set_content(ASKS)
    with pytest.raises(BlockedTestError, match="not allowed to change data"):
        ActionExecutor.toggle(page, {"action": "toggle", "selector": "#allow"}, _ctx(may_change_data=False))
    assert page.text_content("#state") == "off" and page.locator(".swal2-popup").count() == 0


def test_a_question_that_the_next_step_answers_is_left_to_it(page) -> None:
    page.set_content(ASKS)
    page.click("#allow")
    ctx = _ctx(may_change_data=True, next_step={"action": "click", "selector": ".swal2-confirm"})
    assert answer_confirmation(page, ctx, wait_ms=200) is None
    assert page.locator(".swal2-popup").count() == 1


def test_text_that_an_append_button_adds_is_expected_by_the_check(page) -> None:
    page.set_content(TEMPLATE)
    ctx = _ctx(remember={"#body"})
    ActionExecutor.fill(page, {"action": "fill", "selector": "#body", "value": "Your ticket is ready."}, ctx)
    ActionExecutor.click(page, {"action": "click", "selector": "#append", "target_description": "Append variable button"}, ctx)
    assert ctx["fields"]["#body"]["now"] == "Your ticket is ready. {{customer_name}}"
    assert any("added “{{customer_name}}”" in n for n in ctx["notes"])
    AssertionEngine.assert_value(page, {"action": "assert_value", "selector": "#body"}, ctx)  # passes


def test_the_place_where_it_went_wrong_is_marked_in_red(page) -> None:
    page.set_content('<div style="height:2000px"></div><input id="name" value="Ann"><p>Name</p>')
    _mark_problem(page, "#name", "Expected 'Name field' to be 'Bob', but it is 'Ann'.")
    box = page.locator(".__wt_problem")
    assert box.count() == 1
    mark, field = box.bounding_box(), page.locator("#name").bounding_box()
    assert mark["x"] < field["x"] and mark["y"] < field["y"]  # around the field, which was scrolled into view
    assert 0 <= field["y"] <= page.viewport_size["height"]
    assert "Problem here" in box.get_attribute("data-label")
    assert "Problem here" not in page.inner_text("body")  # a later check of the page's text never finds the label
    _unmark_problem(page)
    assert box.count() == 0


def test_a_missing_element_gets_a_red_bar_instead(page) -> None:
    page.set_content("<p>Hello</p>")
    _mark_problem(page, "#gone", "Element 'Save button' was not found.")
    assert page.locator(".__wt_problem").count() == 1


LATE_MESSAGE = """
<button id="next" onclick="this.textContent='clicked'">Next</button>
<div class="swal2-container" style="position:fixed;inset:0;background:rgba(0,0,0,.4)">
  <div class="swal2-popup" role="dialog"><h2 class="swal2-title">Saved Successfully</h2>
  <div class="swal2-html-container">Updated Successfully</div>
  <button class="swal2-confirm" onclick="document.querySelector('.swal2-container').remove()">OK</button></div>
</div>
"""


def test_a_late_saved_message_is_closed_before_the_next_click(page) -> None:
    from app.automation.confirm_dialogs import close_leftover_message

    page.set_content(LATE_MESSAGE)
    ctx: dict = {}
    # A step that clicks the OK itself is left to do it.
    assert close_leftover_message(page, ctx, {"action": "click", "selector": ".swal2-confirm"}) is False
    assert close_leftover_message(page, ctx, {"action": "click", "selector": "#next"}) is True
    assert ctx["page_messages"] == ["Saved Successfully Updated Successfully"]
    page.click("#next", timeout=2000)  # nothing covers it any more
    assert page.inner_text("#next") == "clicked"


def test_a_question_is_never_closed_as_a_leftover(page) -> None:
    from app.automation.confirm_dialogs import close_leftover_message

    page.set_content(ASKS)
    page.click("#allow")
    assert close_leftover_message(page, {}, {"action": "click", "selector": "#next"}) is False
    assert page.locator(".swal2-popup").count() == 1
