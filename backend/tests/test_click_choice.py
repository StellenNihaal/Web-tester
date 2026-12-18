"""The tool decides itself whether the element in front of it is the one that the approved test means."""
import pytest
from playwright.sync_api import sync_playwright

from app.automation.frontend_executor import FRONTEND_ACTION_REGISTRY
from app.automation.playwright_services import BlockedTestError
from app.services.failure_explanation import step_notes

REPORT = "<script>addEventListener('click', e => out.textContent += (e.target.innerText || e.target.id) + ';')</script><p id=out></p>"


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


def _click(browser, html, selector, described, *, before=(), **step):
    page = browser.new_page()
    try:
        page.set_content(html + REPORT)
        ctx = {"secret_map": {}, "active_frame": None, "element_timeout_ms": 800, "action_timeout_ms": 1500}
        for s in [*before, {"action": "click", "selector": selector, "target_description": described, **step}]:
            FRONTEND_ACTION_REGISTRY[s["action"]](page, s, ctx)
        return page.locator("#out").inner_text(), ctx.get("notes") or []
    finally:
        page.close()


@pytest.mark.parametrize(
    "html,described",
    [
        ("<button>Save</button>", "Save button"),
        ("<button>Save changes</button>", "Save button"),
        ("<button>Next</button><a href='#n'>Next call report</a>", "Next call button"),
        ("<button>حفظ</button>", "Save button"),  # another language: the approved element is used
        ("<button>Save</button>", None),
    ],
)
def test_the_approved_element_is_clicked_when_nothing_speaks_against_it(browser, html, described):
    clicked, notes = _click(browser, html, "button", described)
    assert clicked and not notes


def test_the_right_button_is_used_when_the_place_belongs_to_another_one_now(browser):
    html = "<div><button>Discard changes</button><button>Save changes</button></div>"
    clicked, notes = _click(browser, html, "button:nth-of-type(1)", "Save changes button")
    assert clicked == "Save changes;"
    assert "Discard changes" in notes[0]


def test_the_button_is_found_by_its_name_when_the_place_is_gone(browser):
    clicked, notes = _click(browser, "<button>Save</button><button>Cancel</button>", "#old > button", "Save button")
    assert clicked == "Save;" and notes


def test_the_button_in_the_page_goes_before_the_one_in_the_menu(browser):
    html = "<nav><a href='#x'>Add staff</a></nav><main><button>Add staff</button></main>"
    clicked, _ = _click(browser, html, "#gone", "Add staff button")
    assert clicked == "Add staff;"


def test_nothing_is_guessed_when_two_buttons_fit(browser):
    with pytest.raises(BlockedTestError):
        _click(browser, "<button>Edit</button><button>Edit</button>", "#gone", "Edit button")


@pytest.mark.parametrize("label", ["Delete staff", "Log out", "Pay now", "Remove"])
def test_a_button_that_does_harm_is_not_clicked_by_mistake(browser, label):
    with pytest.raises(BlockedTestError, match="Not clicked on purpose"):
        _click(browser, f"<button>{label}</button>", "button", "Staff button")


def test_a_test_that_is_about_deleting_still_deletes(browser):
    assert _click(browser, "<button>Delete</button>", "button", "Delete button")[0] == "Delete;"


def test_a_search_never_ends_on_a_harmful_button(browser):
    with pytest.raises(BlockedTestError):
        _click(browser, "<button>Delete staff</button>", "#gone", "Staff button")


POP_UP = ("<button id=s>Save</button><div id=pop {role} style='position:fixed;inset:0;background:#0008;display:{show}'>"
          "<p>{text}</p>{inside}<button onclick=\"pop.style.display='none'\">{close}</button></div>")


def test_a_welcome_pop_up_is_closed(browser):
    html = POP_UP.format(role="", show="block", text="Welcome!", inside="<button>Watch</button>", close="Close")
    clicked, notes = _click(browser, html, "#s", "Save button")
    assert clicked == "Close;Save;" and "pop-up" in notes[0]


@pytest.mark.parametrize(
    "inside,close", [("", "I agree"), ("", "Close account"), ("<input>", "Close"), ("<i class=h-captcha></i>", "Close")]
)
def test_other_pop_ups_stay(browser, inside, close):
    html = POP_UP.format(role="", show="block", text="Hello", inside=inside, close=close)
    with pytest.raises(BlockedTestError, match="covered"):
        _click(browser, html, "#s", "Save button")


def test_a_pop_up_that_the_test_opened_stays(browser):
    html = "<button id=o onclick=\"pop.style.display='block'\">Open</button>" + POP_UP.format(
        role="role=dialog", show="none", text="Details", inside="", close="Close"
    )
    with pytest.raises(BlockedTestError, match="covered"):
        _click(browser, html, "#s", "Save button", before=[{"action": "click", "selector": "#o"}])


def test_the_report_gets_one_note_per_step():
    states = [{"source": "step 1"}, {"source": "step 2", "notes": ["A.", "B."]}]
    assert step_notes([{}, {}], {"step_results": states}) == ["", "A. B."]
    assert step_notes([{}, {}], {"step_results": states[:1]}) == []
