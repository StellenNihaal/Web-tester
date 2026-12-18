"""The video shows what the website answered to a click, even when the answer is far from the button."""

import pytest
from playwright.sync_api import sync_playwright

from app.automation.frontend_executor import _show_page_message, _show_visual_indicator
from app.automation.setting_fields import visible_messages

LONG_FORM = """
<form onsubmit="event.preventDefault(); document.getElementById('err').textContent = 'The name field is required.'">
  <label>Name <input id="name"></label>
  <div id="err" class="invalid-feedback"></div>
  <div style="height: 3000px">Many more fields</div>
  <button id="save">Save</button>
</form>
"""


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        yield browser.new_page(viewport={"width": 1280, "height": 720})
        browser.close()


def test_the_message_is_brought_into_view_named_and_outlined(page) -> None:
    page.set_content(LONG_FORM)
    _show_visual_indicator(page, "Step 3: Click Save", selector="#save", is_click=True)
    page.click("#save")
    said = visible_messages(page)
    assert said == ["The name field is required."]
    assert page.evaluate("document.getElementById('err').getBoundingClientRect().top") < 0  # out of view

    assert _show_page_message(page, said) is True
    top = page.evaluate("document.getElementById('err').getBoundingClientRect().top")
    assert 0 <= top <= 720
    assert page.evaluate("document.getElementById('__wt_action_badge').dataset.label") == (
        "Website says: The name field is required."
    )
    assert page.locator("#__wt_highlight_box").count() == 1
    assert visible_messages(page) == said  # the label is not page text that a check could find


def test_nothing_breaks_when_the_message_is_gone(page) -> None:
    page.set_content("<p>Saved</p>")
    assert _show_page_message(page, ["Data Saved Successfully"]) is False
