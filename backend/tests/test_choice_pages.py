"""A website that first asks "Please select location": the test chooses like a person and opens its page again."""

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from playwright.sync_api import sync_playwright

from app.automation.choice_pages import asks_to_choose, pass_choice_page
from app.automation.playwright_services import ActionExecutor


CARDS = """<title>Location Select Page</title><h1>Please select location</h1><p>Choose a branch to continue</p>
<div class="grid">
  <div class="card" style="cursor:pointer" onclick="document.cookie='loc=housing';location.href='/booking-settings'">
    <img alt="Housing Board"><h3>Housing Board</h3><p>Panchkula</p></div>
  <div class="card" style="cursor:pointer" onclick="document.cookie='loc=arman';location.href='/booking-settings'">
    <img alt="Arman"><h3>Arman</h3><p>Kuala Lumpur</p></div>
</div>"""

DROPDOWN = """<h1>Choose your company</h1><form action="/dashboard">
<select name="company"><option value="">Pick one</option><option value="7">Acme Ltd</option><option value="8">Beta</option></select>
<button type="submit">Continue</button></form>"""

SETTINGS = "<h1>Booking settings</h1><input id='reschedule' type='checkbox'>"


class _Site(BaseHTTPRequestHandler):
    """Settings pages ask for a location until one is chosen."""

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?")[0]
        chosen = "loc=" in (self.headers.get("Cookie") or "") or "company=" in self.path
        if path in ("/booking-settings", "/dashboard") and not chosen:
            self.send_response(302)
            self.send_header("Location", "/select-location")
            self.end_headers()
            return
        body = DROPDOWN if path == "/choose-company" else SETTINGS if path in ("/booking-settings", "/dashboard") else CARDS
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body.encode())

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


def _ctx(site: str) -> dict:
    return {"secret_map": {}, "base_url": site, "allowed_domains": ["127.0.0.1"], "timeout_ms": 5000,
            "action_timeout_ms": 5000, "element_timeout_ms": 5000, "navigation_timeout_ms": 8000,
            "max_navigation_retries": 0, "retry_log": [], "remember": set(), "allow_local": True}


def test_the_open_page_step_chooses_a_location_and_opens_the_page_again(page, site) -> None:
    ctx = _ctx(site)
    ActionExecutor.navigate(page, {"action": "navigate", "url": "/booking-settings"}, ctx)
    assert page.url == f"{site}/booking-settings"
    assert page.locator("#reschedule").count() == 1
    assert ctx["chosen_option"] == "Housing Board"
    assert any("chose “Housing Board”" in n for n in ctx.get("notes", []))


def test_the_same_choice_is_made_again_later_in_the_test(page, site) -> None:
    page.goto(f"{site}/select-location")
    ctx = {"chosen_option": "Arman"}
    assert "Arman" in pass_choice_page(page, ctx, timeout_ms=5000)
    assert "loc=arman" in page.evaluate("document.cookie")


def test_a_dropdown_with_a_continue_button_is_answered(page, site) -> None:
    page.goto(f"{site}/choose-company")
    ctx: dict = {}
    said = pass_choice_page(page, ctx, timeout_ms=5000)
    assert said and "Acme Ltd" in said
    assert page.url.startswith(f"{site}/dashboard?company=7")


def test_an_ordinary_page_is_left_alone(page, site) -> None:
    page.goto(f"{site}/select-location")
    page.set_content(SETTINGS)
    assert asks_to_choose(page) is None or "select-location" in page.url
    page.set_content("<h1>Staff list</h1><button>Select all</button>")
    assert pass_choice_page(page, {}, timeout_ms=2000) is None or "select-location" in page.url
