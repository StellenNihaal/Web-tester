"""Lists and switches that a website draws itself must not block a test, and Save must be answered before going on."""
import http.server
import threading
import time

import pytest
from playwright.sync_api import sync_playwright

from app.automation.frontend_executor import FRONTEND_ACTION_REGISTRY
from app.automation.playwright_services import BlockedTestError
from app.models.discovery import DiscoveredPage
from app.services.failure_explanation import _failed_check
from app.services.prompt_templates import _prune_element
from app.services.test_validator import validate_frontend_generation

# Built like Select2: the real list is 1 pixel wide, and choosing in the drawn list fires jQuery-style events only.
PAGE = """<style>
.select2-hidden-accessible{position:absolute!important;width:1px!important;height:1px!important;padding:0!important;border:0!important;overflow:hidden}
.select2-container{display:block;width:300px;margin-top:0} .select2-selection{display:block;height:30px;border:1px solid}
.switch{position:relative;display:inline-block;width:40px;height:20px} .switch input{opacity:0;width:0;height:0}
.slider{position:absolute;inset:0;background:#aaa}
.cover{position:fixed;inset:0;background:#0008}</style>
<div style="position:relative"><select id="loc" MULTI class="select2-hidden-accessible"><option value="">Choose</option>
<option value="111">Housing Board</option><option value="131">Arman</option></select>
<span class="select2 select2-container"><span class="selection"><span class="select2-selection">&nbsp;</span></span></span></div>
<label class="switch"><input type="checkbox" id="on"><span class="slider"></span></label>
<select id="plain"><option>A</option><option>B</option></select>
<p id="out"></p>
<script>
const loc = document.getElementById('loc'), box = document.querySelector('.select2-selection');
box.onclick = () => {
  const open = document.createElement('div');
  open.className = 'select2-container select2-container--open';
  for (const o of loc.options) {
    if (!o.value) continue;
    const li = document.createElement('div');
    li.className = 'select2-results__option'; li.textContent = o.text;
    li.onclick = () => { if (!loc.multiple) loc.value = ''; o.selected = !(loc.multiple && o.selected);
      box.textContent = o.text; out.textContent += 'chosen ' + o.value + ';'; open.remove(); };
    open.append(li);
  }
  document.body.append(open);
};
</script>"""


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


def _do(page, *steps, **ctx):
    ctx = {"secret_map": {}, "active_frame": None, "element_timeout_ms": 1500, "assertion_timeout_ms": 1500, **ctx}
    for step in steps:
        FRONTEND_ACTION_REGISTRY[step["action"]](page, step, ctx)
    return ctx


@pytest.mark.parametrize("multi", ["", "multiple"])
def test_a_list_drawn_by_the_website_is_used_like_a_user_does(browser, multi):
    page = browser.new_page()
    page.set_content(PAGE.replace("MULTI", multi))
    _do(page, {"action": "select", "selector": "#loc", "value": "Housing Board"})
    assert page.locator("#loc").evaluate("e => [...e.selectedOptions].map(o => o.value)") == ["111"]
    assert page.locator(".select2-selection").inner_text() == "Housing Board"
    assert page.locator("#out").inner_text() == "chosen 111;"  # the website was told
    page.close()


def test_a_drawn_switch_can_be_changed(browser):
    page = browser.new_page()
    page.set_content(PAGE.replace("MULTI", ""))
    _do(page, {"action": "check", "selector": "#on"}, {"action": "assert_checked", "selector": "#on"})
    _do(page, {"action": "uncheck", "selector": "#on"})
    assert not page.locator("#on").is_checked()
    _do(page, {"action": "toggle", "selector": "#on"})
    assert page.locator("#on").is_checked()
    page.close()


def test_a_real_pop_up_in_front_still_blocks(browser):
    page = browser.new_page()
    page.set_content(PAGE.replace("MULTI", "") + '<div class="cover"></div>')
    with pytest.raises(BlockedTestError, match="covered"):
        _do(page, {"action": "select", "selector": "#plain", "value": "B"})
    page.close()


class _Slow(http.server.BaseHTTPRequestHandler):
    saved: list = []

    def do_GET(self):
        body = ("<p>" + " ".join(self.saved) + "</p>" if self.path == "/list" else
                """<button onclick="setTimeout(() => fetch('/save', {method: 'POST'}).then(() => {
                out.textContent = 'The locations field is required.' }), 200)">Save</button><p id="out" role="alert"></p>""")
        self._answer(body)

    def do_POST(self):
        time.sleep(0.8)
        try:
            self._answer("ok")
            self.saved.append("Ada")
        except OSError:
            pass

    def _answer(self, text):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(text.encode())

    def log_message(self, *args):
        pass


def test_the_page_is_not_left_before_save_is_answered(browser):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Slow)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    page = browser.new_page()
    page.goto(f"{base}/new")
    ctx = _do(page, {"action": "click", "selector": "button"})
    assert ctx["page_messages"] == ["The locations field is required."]
    page.goto(f"{base}/list")
    _do(page, {"action": "assert_text", "selector": "body", "expected_text": "Ada"})
    page.close()
    server.shutdown()


def test_a_text_check_waits_for_the_results(browser):
    page = browser.new_page()
    page.set_content("<p id=r>Loading</p><script>setTimeout(() => { r.textContent = 'Ada' }, 700)</script>")
    _do(page, {"action": "assert_text", "selector": "body", "expected_text": "Ada"})
    page.close()


def test_the_explanation_gives_the_websites_own_message():
    click = {"action": "click", "target_description": "Save button"}
    earlier = [{"action": "fill", "value": "QA {{UNIQUE}}"}, click, {"action": "navigate", "url": "/staff"}]
    check = {"action": "assert_text", "expected_text": "QA {{UNIQUE}}"}
    happened, _ = _failed_check(check, earlier, "https://s.test/staff", "", ["The locations field is required."])
    assert "The locations field is required." in happened and "UNIQUE" not in happened
    happened, _ = _failed_check(check, earlier, "https://s.test/staff", "")
    assert "probably not saved" in happened


LOCATIONS = {"tag": "select", "type": "select", "selector": "#loc", "near_text": "Locations*", "visible": True,
             "in_menu": False, "options": [{"value": "", "text": "Choose"}, {"value": "1", "text": "Housing Board"}]}


def test_a_star_marks_a_required_field():
    assert _prune_element(LOCATIONS)["required"] is True
    assert "required" not in _prune_element({**LOCATIONS, "near_text": "Locations* Address"})


@pytest.mark.parametrize("title,added", [("Create a staff member", True), ("Reject staff with invalid email", False)])
def test_a_forgotten_required_list_is_chosen(title, added):
    name = {"tag": "input", "type": "text", "selector": "#n", "near_text": "Name*", "visible": True, "in_menu": False}
    save = {"tag": "button", "text": "Save", "selector": "#save", "visible": True, "in_menu": False}
    pages = [
        DiscoveredPage(url="https://s.test/staff/create", route_path="/staff/create", title="staff",
                       interactive_elements={"forms": [{"fields": [name, LOCATIONS]}], "buttons": [save]}),
        DiscoveredPage(url="https://s.test/staff", route_path="/staff", title="staff", interactive_elements={}),
    ]
    payload = {"test_cases": [{
        "test_case_id": "FE-001", "title": title, "description": "Adds someone.", "category": "forms", "priority": "P1",
        "severity": "high", "target_route": "/staff/create", "expected_result": "The list shows the name.",
        "steps": [
            {"action": "navigate", "url": "/staff/create"}, {"action": "fill", "selector": "#n", "value": "Ada"},
            {"action": "click", "selector": "#save"}, {"action": "navigate", "url": "/staff"},
            {"action": "assert_text", "selector": "body", "expected_text": "Ada"},
        ],
    }]}
    (case,) = validate_frontend_generation(payload, pages, environment="staging")
    chosen = [s.value for s in case.steps if s.action == "select"]
    assert chosen == (["Housing Board"] if added else [])
