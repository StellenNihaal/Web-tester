"""The crawler looks inside a page: it opens panels such as "✎" or "Create Assistant", never Save or Delete,
stops every request that could change data, and notes which button shows each hidden field."""

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from playwright.sync_api import sync_playwright

from app.schemas.test_generation import FrontendActionStep, FrontendGeneratedCase
from app.services.page_panels import explore_panels, mark_opened_fields, openers_of
from app.services.selector_grounding import click_openers_first
from app.services.website_analyzer import _DOM_INSPECTION_SCRIPT

DASHBOARD = """<title>Dashboard</title><h1>Assistants</h1>
<button id="create" onclick="document.getElementById('panel').style.display='block';
  fetch('/api/track', {method: 'POST', body: 'opened'})">Create Assistant</button>
<button id="delete" onclick="fetch('/api/delete', {method: 'POST'})">Delete all</button>
<button id="away" onclick="location.href='/elsewhere'">More details</button>
<div id="panel" style="display:none">
  <form id="assistant-form">
    <label for="aname">Assistant name *</label><input id="aname" name="assistant_name" required>
    <label for="voice">Voice</label><select id="voice" name="voice"><option value="a">Alloy</option></select>
    <button id="save" type="submit">Save</button>
  </form>
</div>"""


class _Site(BaseHTTPRequestHandler):
    posts: list[str] = []

    def do_GET(self) -> None:  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write((DASHBOARD if self.path.startswith("/dashboard") else "<h1>Elsewhere</h1>").encode())

    def do_POST(self) -> None:  # noqa: N802
        _Site.posts.append(self.path)
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args) -> None:
        pass


@pytest.fixture(scope="module")
def site():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture
def page(browser):
    context = browser.new_context()
    yield context.new_page()
    context.close()


def test_only_buttons_that_open_something_are_chosen() -> None:
    dom = {"buttons": [
        {"selector": "#a", "text": "Create Assistant"}, {"selector": "#b", "text": "✎"},
        {"selector": "#c", "text": "Save"}, {"selector": "#d", "text": "Delete"}, {"selector": "#e", "text": "Start call"},
        {"selector": "#f", "text": "Call settings", "role": "tab"}, {"selector": "#g", "text": "Edit", "table_row": 3},
        {"selector": "#h", "text": "Add", "type": "submit"}, {"selector": "#i", "text": "Edit", "in_menu": True},
    ]}
    assert [b["selector"] for b in openers_of(dom)] == ["#a", "#b"]


def test_the_crawler_opens_the_panel_and_notes_its_fields_without_changing_anything(page, site) -> None:
    _Site.posts.clear()
    url = f"{site}/dashboard"
    page.goto(url)
    dom = page.evaluate(_DOM_INSPECTION_SCRIPT)

    panels = explore_panels(page, url, dom, timeout_ms=5000)

    assert [p["opened_by"]["text"] for p in panels] == ["Create Assistant"]
    assert {f.get("name") for f in panels[0]["fields"]} >= {"assistant_name", "voice"}
    assert _Site.posts == []  # the POST of the opener was stopped; Save and Delete were never clicked
    assert page.url == url  # "More details" left the page: the page was opened again
    assert page.locator("#panel").is_hidden()

    mark_opened_fields(dom, panels)
    name = next(f for form in dom["forms"] for f in form["fields"] if f.get("name") == "assistant_name")
    assert name["opened_by"]["text"] == "Create Assistant"
    assert dom["panels"][0]["field_count"] >= 2


def test_a_panel_built_only_when_it_opens_is_added_to_the_page() -> None:
    elements = {"buttons": [{"selector": "#edit", "text": "✎"}]}
    panel = {"opened_by": {"selector": "#edit", "text": "✎"}, "fields": [{"selector": "#smtp", "name": "smtp"}], "buttons": []}
    mark_opened_fields(elements, [panel])
    assert elements["standalone_inputs"] == [{"selector": "#smtp", "name": "smtp", "visible": False, "opened_by": panel["opened_by"]}]


def test_a_test_that_uses_a_panel_field_clicks_the_opener_first() -> None:
    class _Page:
        interactive_elements = {"standalone_inputs": [
            {"selector": "#aname", "name": "assistant_name", "visible": False, "opened_by": {"selector": "#create", "text": "Create Assistant"}},
        ]}

    case = FrontendGeneratedCase(
        test_case_id="FE-001", title="Create an assistant", description="Adds an assistant", category="functional",
        priority="P1", severity="high", target_route="/dashboard", expected_result="Saved",
        steps=[
            FrontendActionStep(action="navigate", url="/dashboard"),
            FrontendActionStep(action="fill", selector="#aname", value="QA", target_description="Assistant name"),
        ],
    )
    fixed = click_openers_first(case, {"/dashboard": _Page()}, lambda r: r)
    assert [(s.action, s.selector) for s in fixed.steps] == [("navigate", None), ("click", "#create"), ("fill", "#aname")]
    assert click_openers_first(fixed, {"/dashboard": _Page()}, lambda r: r) is fixed  # opened already: nothing added
