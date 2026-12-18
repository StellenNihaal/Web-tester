"""Tests that change a setting must save it, look again after reopening the page, and put the old value back."""
import http.server
import threading
from types import SimpleNamespace
from urllib.parse import parse_qs

import pytest
from playwright.sync_api import sync_playwright

from app.automation.browser_scenario import BrowserScenarioError, compile_browser_scenario
from app.automation.frontend_executor import FRONTEND_ACTION_REGISTRY, FrontendExecutor
from app.automation.setting_fields import remembered_fields
from app.models.discovery import DiscoveredPage
from app.services.failure_explanation import step_outcomes
from app.services.prompt_templates import _is_usable_button
from app.schemas.test_generation import FrontendActionStep
from app.services.setting_tests import saves_data
from app.services.test_validator import TestValidationError, validate_frontend_generation

BOX = "div > label:nth-of-type(1) > input"


def _field(selector, type_="checkbox", label=None, **more):
    return {"tag": "input", "type": type_, "selector": selector, "label": label, "visible": True, "in_menu": False, **more}


def _page(route="/language-settings", fields=(), buttons=(), title="Language Setting"):
    return DiscoveredPage(
        url=f"https://site.test{route}", route_path=route, title=title,
        interactive_elements={"forms": [{"id": None, "fields": list(fields)}], "buttons": list(buttons)},
    )


SAVE = {"tag": "button", "text": "Save", "selector": "form > button", "visible": True, "in_menu": False}


def _case(steps, route="/language-settings", **more):
    return {"test_cases": [{
        "test_case_id": "FE-001", "title": "Select an additional language", "description": "Ticks Arabic.",
        "category": "forms", "priority": "P1", "severity": "medium", "target_route": route, "preconditions": [],
        "steps": [{"action": "navigate", "url": route}, *steps], "expected_result": "Arabic is selected.", **more,
    }]}


TICK_ONLY = [
    {"action": "check", "selector": BOX, "target_description": "Arabic checkbox"},
    {"action": "assert_text", "selector": "body", "expected_text": "Arabic"},
]


def test_a_tick_without_save_becomes_a_save_and_check_test():
    page = _page(fields=[_field(BOX, label="Arabic")], buttons=[SAVE])
    (case,) = validate_frontend_generation(_case(TICK_ONLY), [page], environment="staging")
    assert [s.action for s in case.steps] == [
        "navigate", "toggle", "click", "navigate", "assert_value",
        "restore_value", "click", "navigate", "assert_value",
    ]
    assert case.is_destructive
    assert "save" in case.title


def test_the_label_may_hold_more_than_the_text_that_is_checked():
    page = _page(fields=[_field(BOX, "radio", label="Arabic\nToken\nL0002")], buttons=[SAVE])
    (case,) = validate_frontend_generation(_case(TICK_ONLY), [page], environment="production")
    assert case.steps[-1].action == "assert_value"
    (case,) = validate_frontend_generation(_case(TICK_ONLY), [page], environment="staging")
    assert case.is_destructive


def test_production_never_saves_and_says_so():
    page = _page(fields=[_field(BOX, label="Arabic")], buttons=[SAVE])
    (case,) = validate_frontend_generation(_case(TICK_ONLY), [page], environment="production")
    assert [s.action for s in case.steps] == ["navigate", "check", "assert_value"]
    assert not case.is_destructive
    assert "production" in case.expected_result


def test_production_refuses_a_test_that_saves():
    page = _page(fields=[_field(BOX, label="Arabic")], buttons=[SAVE])
    steps = [TICK_ONLY[0], {"action": "click", "selector": SAVE["selector"]},
             {"action": "assert_value", "selector": BOX}, {"action": "restore_value", "selector": BOX}]
    with pytest.raises(TestValidationError, match="production"):
        validate_frontend_generation(_case(steps), [page], environment="production")


@pytest.mark.parametrize(
    "route,title,field",
    [
        ("/payment-settings", "Payment Settings", _field(BOX, label="Arabic")),
        ("/change-password", "Settings", _field(BOX, label="Arabic")),
        ("/general-settings", "Settings", _field(BOX, "text", label="API key")),
        ("/staff/create", "staff", _field(BOX, label="Arabic")),
    ],
)
def test_risky_and_create_pages_are_not_saved_automatically(route, title, field):
    page = _page(route, [field], [SAVE], title)
    (case,) = validate_frontend_generation(_case(TICK_ONLY, route), [page], environment="staging")
    assert "click" not in [s.action for s in case.steps]
    assert not case.is_destructive


def test_a_test_of_wrong_input_is_left_alone():
    page = _page(fields=[_field("#n", "text", label="Number")], buttons=[SAVE])
    steps = [{"action": "fill", "selector": "#n", "value": "-1"}, {"action": "click", "selector": SAVE["selector"]},
             {"action": "assert_visible", "selector": "#n"}]
    payload = _case(steps, title="Invalid number is refused")
    (case,) = validate_frontend_generation(payload, [page], environment="staging")
    assert [s.action for s in case.steps] == ["navigate", "fill", "click", "assert_visible"]


def test_clicking_a_nameless_menu_button_is_discarded():
    button = {"tag": "button", "text": "", "near_text": "Notification settings", "selector": "div > button",
              "visible": True, "in_menu": True}
    pages = [_page(buttons=[button]), _page("/whatsapp-integration")]
    steps = [{"action": "click", "selector": "div > button"}, {"action": "assert_url", "url": "/whatsapp-integration"}]
    with pytest.raises(TestValidationError, match="without a name"):
        validate_frontend_generation(_case(steps), pages, environment="staging")
    assert not _is_usable_button(button)
    assert _is_usable_button({**button, "in_menu": False})


def test_checking_a_field_that_was_never_changed_is_refused():
    with pytest.raises(BrowserScenarioError, match="no earlier step changes"):
        compile_browser_scenario(
            {"steps": [{"action": "navigate", "url": "/"}, {"action": "assert_value", "selector": "#a"}]},
            base_url="https://site.test",
        )


def test_step_outcomes_follow_the_recorded_results():
    steps = [{"action": "navigate"}, {"action": "click"}, {"action": "assert_url"}, {"action": "assert_title"}]
    states = [{"source": f"step {i}", "action": s["action"], "status": status}
              for i, (s, status) in enumerate(zip(steps, ["passed", "passed", "failed", "not_run"]), 1)]
    assert step_outcomes(steps, {"step_results": states}) == ["passed", "passed", "failed", "not_run"]
    assert step_outcomes([{"action": "click"}, *steps[1:]], {"step_results": states}) == []  # edited since
    assert step_outcomes(steps, {}) == []


class _Site(http.server.BaseHTTPRequestHandler):
    """A settings page that saves in the background, like Livewire does, and shows the values by script."""

    saved: dict = {}
    saves = True

    def do_GET(self):
        s = self.saved
        html = f"""<form onsubmit="event.preventDefault(); setTimeout(() => fetch('/save', {{method:'POST',
            body: new URLSearchParams({{box: b.checked, color: c.value, kind: document.querySelector('[name=k]:checked').value}})}}), 100)">
            <input type=checkbox id=b><input id=c><input type=radio name=k value=x><input type=radio name=k value=y id=y>
            <button>Save</button></form>
            <script>setTimeout(() => {{ b.checked = {str(s['box']).lower()}; c.value = '{s['color']}';
            document.querySelector('[name=k][value={s['kind']}]').checked = true; }}, 50)</script>"""
        self._answer(html)

    def do_POST(self):
        import time
        time.sleep(0.5)
        form = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode(), keep_blank_values=True)
        if type(self).saves:
            self.saved.update(box=form["box"][0] == "true", color=form["color"][0].lower(), kind=form["kind"][0])
        self._answer("ok")

    def _answer(self, text):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(text.encode())

    def log_message(self, *args):
        pass


@pytest.fixture
def site():
    _Site.saved = {"box": True, "color": "#ffffff", "kind": "y"}
    _Site.saves = True
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def _flow():
    fields = ["#b", "#c", "#y"]
    checks = [{"action": "assert_value", "selector": f} for f in fields]
    again = [{"action": "click", "selector": "button"}, {"action": "navigate", "url": "/s"}]
    return [
        {"action": "navigate", "url": "/s"},
        {"action": "toggle", "selector": "#b"}, {"action": "fill", "selector": "#c", "value": "#AABBCC"},
        {"action": "toggle", "selector": "#y"}, *again, *checks,
        *({"action": "restore_value", "selector": f} for f in fields), *again, *checks,
    ]


def _run(base, steps, on_step=lambda step: None):
    ctx = {
        "base_url": base, "allowed_domains": ["127.0.0.1"], "allow_local": True, "secret_map": {}, "retry_log": [],
        "responses_log": [], "healing_log": [], "active_frame": None, "typed_only": [], "element_timeout_ms": 3000,
        "assertion_timeout_ms": 1500, "remember": remembered_fields(steps), "expects_homepage": True,
    }
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        try:
            for step in steps:
                on_step(step)
                FRONTEND_ACTION_REGISTRY[step["action"]](page, step, ctx)
            return None, None
        except AssertionError as exc:
            return exc, FrontendExecutor._put_settings_back(page, steps, ctx)
        finally:
            browser.close()


def test_the_change_is_saved_checked_and_put_back(site):
    seen = []
    error, _ = _run(site, _flow(), lambda s: seen.append(dict(_Site.saved)) if s["action"] == "restore_value" else None)
    assert error is None
    assert seen[0] == {"box": False, "color": "#aabbcc", "kind": "x"}
    assert _Site.saved == {"box": True, "color": "#ffffff", "kind": "y"}


def test_a_site_that_does_not_save_is_reported(site):
    _Site.saves = False
    error, _ = _run(site, _flow())
    assert "to be not ticked, but it is ticked" in str(error)


def test_a_test_that_stops_after_save_still_puts_the_settings_back(site):
    steps = _flow()
    original = dict(_Site.saved)

    def stop(step):
        if step["action"] == "assert_value":
            assert _Site.saved != original
            raise AssertionError("stop")

    error, put_back = _run(site, steps, stop)
    assert str(error) == "stop" and put_back is True
    assert _Site.saved == original


def test_nothing_is_undone_before_anything_was_saved():
    assert FrontendExecutor._put_settings_back(SimpleNamespace(), _flow(), {}) is None


def _step(action: str, about: str, value: str | None = None) -> FrontendActionStep:
    return FrontendActionStep(action=action, selector="#x", target_description=about, value=value)


@pytest.mark.parametrize(
    ("title", "steps", "expected"),
    [
        ("Create a new service", [("fill", "Service name field", "A"), ("click", "Create button")], True),
        ("Create staff with only required fields", [("fill", "Name", "A"), ("click", "Save button")], True),
        ("Trigger Next call", [("click", "Next call button")], True),
        ("Reject service creation when the name is empty", [("select", "Location", "A"), ("click", "Create button")], False),
        ("Forgot password with unregistered email", [("fill", "Email", "a@example.com"), ("click", "Send link")], False),
        ("Open the form", [("click", "Add staff button")], False),
        ("Filter bookings", [("select", "Status filter", "A"), ("click", "Reset filters button")], False),
        ("Search staff", [("fill", "Search input", "A"), ("click", "Submit")], False),
        ("Log in", [("fill", "User", "{{AUTH_USERNAME}}"), ("click", "Submit")], False),
    ],
)
def test_a_test_that_fills_in_and_sends_a_form_is_destructive(title, steps, expected) -> None:
    assert saves_data(title, [_step(*s) for s in steps]) is expected
