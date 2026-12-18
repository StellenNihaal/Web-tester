"""What the AI is told about a page: usable elements, without developer toolbars, and forms before repeated records."""
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from app.services.prompt_templates import _compact_interactive_elements, build_frontend_prompt
from app.services.route_discovery import _FORM_PAGE_RE, _kind_of_page
from app.services.test_generator import _looks_destructive, _tests_wanted
from app.services.website_analyzer import analyze_page

_PAGE = """
<html><head><title>Staff</title></head><body>
<nav><button>Menu</button></nav>
<div id="list">
  <input placeholder="Search..." type="text">
  <div>Role <select wire:model.live="role"><option value="">All roles</option><option>Admin</option></select></div>
  <button wire:click="export">Export</button>
  <table><tr><td>Anna <button><svg></svg></button></td></tr><tr><td>Ben <button><svg></svg></button></td></tr></table>
  <button style="display:none">Hidden one</button>
</div>
<form id="logoutForm" method="post" action="/logout"><input type="hidden" name="_token"></form>
<div class="phpdebugbar"><form><select name="method"><option>GET</option></select></form><button>Clear</button></div>
</body></html>"""


@pytest.fixture(scope="module")
def analyzed():
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.route("**/*", lambda route: route.fulfill(body=_PAGE, content_type="text/html"))
        page.goto("http://shop.test/staff")
        elements = analyze_page(page, 200, max_scrolls=0).interactive_elements
        found = [page.locator(e["selector"]).count() for e in elements["buttons"] + elements["standalone_inputs"]]
        browser.close()
    return elements, found


def test_every_element_gets_a_selector_that_matches_only_it(analyzed) -> None:
    elements, found = analyzed
    assert len(found) == 7 and set(found) == {1}
    by_text = {b["text"]: b for b in elements["buttons"]}
    assert by_text["Export"]["selector"] == 'button[wire\\:click="export"]'
    assert [b["near_text"] for b in elements["buttons"] if b.get("near_text")] == ["in row 1 of the table", "in row 2 of the table"]
    assert elements["standalone_inputs"][1]["selector"] == 'select[wire\\:model\\.live="role"]'


def test_people_in_a_table_are_not_sent_to_the_ai(analyzed) -> None:
    sent = str(_compact_interactive_elements(analyzed[0]))
    assert "Anna" not in sent and "Ben" not in sent
    assert "in row 1 of the table" in sent and "in row 2" not in sent


def test_a_long_selector_is_not_cut() -> None:
    selector = " > ".join(["div:nth-of-type(2)"] * 12)
    (button,) = _compact_interactive_elements({"buttons": [{"text": "Save", "selector": selector}]})["buttons"]
    assert button["selector"] == selector


@pytest.mark.parametrize(
    ("selector", "expected"), [("#bulkDeleteBtn", True), ('button[wire\\:click="deleteStaff(4)"]', True), ("#saveBtn", False)]
)
def test_a_delete_button_is_recognised_by_its_selector(selector: str, expected: bool) -> None:
    step = SimpleNamespace(
        action="click", selector=selector, text=None, name=None, accessible_name=None, label=None, test_id=None
    )
    assert _looks_destructive(SimpleNamespace(steps=[step]), None) is expected


def test_developer_toolbar_and_empty_forms_do_not_reach_the_ai(analyzed) -> None:
    elements, _ = analyzed
    assert [f["id"] for f in elements["forms"]] == ["logoutForm"]
    compacted = _compact_interactive_elements(elements)
    assert compacted["forms"] == []
    assert compacted["standalone_inputs"][1]["options"] == ["All roles", "Admin"]
    assert [b.get("text") for b in compacted["buttons"]][-2:] == ["Menu", "Hidden one"]


def _page(route: str, elements: dict, links: list[str]):
    return SimpleNamespace(
        route_path=route, url=f"http://shop.test{route}", title=route, http_status=200, requires_auth=True,
        interactive_elements=elements, navigation_links=links,
    )


def test_shared_menu_is_listed_once_but_the_same_button_on_each_page() -> None:
    menu = {"tag": "button", "text": "Theme", "visible": True, "in_menu": True}
    add = {"tag": "button", "text": "Add", "visible": True, "in_menu": False}
    pages = [
        _page(route, {"buttons": [menu, add]}, ["http://shop.test/home", f"http://shop.test{route}/create"])
        for route in ("/staff", "/rooms")
    ]
    project = SimpleNamespace(name="Shop", base_url="http://shop.test", environment_type="staging")
    prompt = build_frontend_prompt(project, pages, [])
    assert prompt.count('"Theme"') == 1 and prompt.count('"Add"') == 2
    assert '"navigation_links":["http://shop.test/staff/create","http://shop.test/home"]' in prompt


def test_pages_with_something_to_fill_in_get_the_most_tests() -> None:
    hidden_only = {"forms": [{"fields": [{"type": "hidden"}]}], "standalone_inputs": [{"type": "text", "visible": False}]}
    assert _tests_wanted(_page("/a", {**hidden_only, "access": "authenticated"}, [])) == 2
    assert _tests_wanted(_page("/b", {"standalone_inputs": [{"type": "text", "visible": True}]}, [])) == 4


def test_records_of_one_kind_are_recognised() -> None:
    assert _kind_of_page("https://a.com/staff/view/404") == _kind_of_page("https://a.com/staff/view/405") == "/staff/view/{id}"
    assert _kind_of_page("https://a.com/staff/create") is None
    assert all(_FORM_PAGE_RE.search(f"https://a.com{p}") for p in ("/staff/create", "/add-counter", "/booking-settings"))
    assert not _FORM_PAGE_RE.search("https://a.com/newsletter")
