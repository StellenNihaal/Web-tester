import pytest
from playwright.sync_api import sync_playwright

from app.automation.confirm_dialogs import answer_confirmation, close_late_messages
from app.automation.playwright_services import ActionExecutor, BlockedTestError, ExecutionRecoveryService
from app.automation.required_fields import EXPECTS_REFUSAL_RE, asked_for

# Like a Livewire "Add staff" form: the website checks the fields when Save is clicked and names the missing ones.
# The Locations list is hidden behind a box drawn by a script, as Tom Select does.
STAFF_FORM = """
<form onsubmit="return false">
  <div><label>Name*</label><input wire:model="name"></div>
  <div><label>Password*</label><input type="password" id="staff_password"></div>
  <div><label>Confirm password*</label><input type="password" id="staff_confimation_password"></div>
  <div><label>Role*</label><select wire:model="role"><option value="">Select role</option><option value="1">Admin</option></select></div>
  <div><label>Counter*</label><select wire:model="counter_id"><option value="">Select counter</option><option value="118">H</option></select></div>
  <div><label>Locations*</label><select id="locations-select" multiple style="display:none"><option value="7">Housing Board</option></select>
       <div class="ts-wrapper" style="width:200px;height:30px">choose…</div></div>
  <div id="errors"></div><p id="saved"></p>
  <button id="save" onclick="doSave()">Save</button>
</form>
<script>
  window.saves = 0;
  function doSave() {
    const missing = [];
    if (!document.querySelector('#staff_password').value) missing.push('The password field is required.');
    if (!document.querySelector('[wire\\\\:model=role]').value) missing.push('The role field is required.');
    if (!document.querySelector('[wire\\\\:model=counter_id]').value) missing.push('The counter field is required.');
    if (![...document.querySelector('#locations-select').selectedOptions].length) missing.push('The Location is required.');
    document.querySelector('#errors').innerHTML = missing.map(m => `<span class="text-danger">${m}</span>`).join('');
    if (!missing.length && document.querySelector('#staff_password').value === document.querySelector('#staff_confimation_password').value) {
      window.saves += 1;
      document.querySelector('#saved').innerHTML = '<span class="alert">Saved successfully</span>';
    }
  }
</script>
"""


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        yield browser
        browser.close()


@pytest.fixture
def page(browser):
    pg = browser.new_page()  # a new page each time: a message handler of one test must not act in the next
    yield pg
    pg.close()


def _ctx(**extra):
    return {"secret_map": {}, "action_timeout_ms": 3000, "timeout_ms": 3000, "element_timeout_ms": 3000,
            "remember": set(), "base_url": "https://app.example.com", "notes": [], **extra}


SAVE = {"action": "click", "selector": "#save", "target_description": "Save button"}


def test_the_fields_the_website_asks_for_are_filled_in_and_saved_again(page) -> None:
    page.set_content(STAFF_FORM)
    page.fill("[wire\\:model=name]", "QA Staff")
    ctx = _ctx(may_change_data=True)
    ActionExecutor.click(page, SAVE, ctx)

    assert page.evaluate("window.saves") == 1
    assert page.input_value("[wire\\:model=role]") == "1"
    assert page.input_value("[wire\\:model=counter_id]") == "118"
    assert page.evaluate("[...document.querySelector('#locations-select').selectedOptions].map(o => o.value)") == ["7"]
    password = page.input_value("#staff_password")
    assert password and page.input_value("#staff_confimation_password") == password
    note = ctx["notes"][-1]
    assert note.startswith("The website asked for password, role, counter, location, which the test had not filled in.")
    assert "Role: “Admin”" in note and "a made-up password" in note and password not in note


def test_a_test_about_a_refused_form_is_left_as_it_is(page) -> None:
    page.set_content(STAFF_FORM)
    ctx = _ctx(may_change_data=True, expects_refusal=bool(EXPECTS_REFUSAL_RE.search("Staff without a role is rejected")))
    ActionExecutor.click(page, SAVE, ctx)
    assert page.evaluate("window.saves") == 0 and page.input_value("[wire\\:model=role]") == ""
    assert not EXPECTS_REFUSAL_RE.search("Create a new staff member")


def test_nothing_is_filled_in_when_the_test_may_not_change_data(page) -> None:
    page.set_content(STAFF_FORM)
    with pytest.raises(BlockedTestError, match="needs password, role, counter, location, which this test does not fill in"):
        ActionExecutor.click(page, SAVE, _ctx(may_change_data=False))
    assert page.evaluate("window.saves") == 0


def test_a_form_still_refused_is_a_gap_in_the_test_not_a_website_bug(page) -> None:
    page.set_content(STAFF_FORM.replace('<option value="118">H</option>', ""))  # no counter to choose from
    with pytest.raises(BlockedTestError, match="needs counter, which this test does not fill in.*not a bug in the website"):
        ActionExecutor.click(page, SAVE, _ctx(may_change_data=True))
    assert page.evaluate("window.saves") == 0


def test_the_names_in_the_websites_messages() -> None:
    assert asked_for(["The locations field is required.", "Please select a counter", "Saved!"]) == ["location", "counter"]


# Save shows "Saved" in a SweetAlert-like message and then the website leaves the form for the list.
SAVED_THEN_LIST = """
<button id="save" onclick="doSave()">Save</button>
<script>
  window.saves = 0;
  function doSave() {
    window.saves += 1;
    document.body.insertAdjacentHTML('beforeend', `<div class="swal2-container"><div class="swal2-popup" role="dialog">
      <div class="swal2-html-container">Success! Data Saved Successfully</div>
      <button class="swal2-confirm" onclick="this.closest('.swal2-container').remove()">OK</button></div></div>`);
    setTimeout(() => { document.body.innerHTML = '<h1>Staff list</h1><div style="display:none"><button type="submit">x</button></div>'; }, 400);
  }
</script>
"""


def test_a_save_whose_message_closes_itself_is_not_clicked_twice(page) -> None:
    page.set_content(SAVED_THEN_LIST)
    ctx = _ctx(may_change_data=True, healing_log=[], current_step=SAVE)
    close_late_messages(page, ctx, frozenset({"click"}))
    ExecutionRecoveryService.run_step_with_recovery(page, 1, SAVE, ActionExecutor.click, ctx, [], 2)
    page.wait_for_timeout(600)
    assert page.evaluate("window.saves") == 1
    assert page.locator("h1").inner_text() == "Staff list"


def test_a_failure_after_the_click_never_clicks_again(page) -> None:
    page.set_content('<button id="save" onclick="window.saves=(window.saves||0)+1">Save</button>')
    log: list = []

    def click_then_fail(pg, step, ctx):
        ActionExecutor.click(pg, step, ctx)
        raise TimeoutError("Timeout 3000ms exceeded")  # something after the click went wrong

    with pytest.raises(TimeoutError):
        ExecutionRecoveryService.run_step_with_recovery(page, 1, SAVE, click_then_fail, _ctx(), log, 2)
    assert page.evaluate("window.saves") == 1


def test_a_message_closed_meanwhile_is_no_error(page) -> None:
    page.set_content(SAVED_THEN_LIST)
    page.click("#save")
    page.wait_for_timeout(450)  # the website went on to the list before the tool closed the message
    assert answer_confirmation(page, _ctx(may_change_data=True), wait_ms=200) is None
