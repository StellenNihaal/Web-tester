import http.server
import socketserver
import threading
from datetime import datetime

import pytest
from playwright.sync_api import sync_playwright

from app.automation.frontend_executor import FRONTEND_ACTION_REGISTRY, FrontendExecutor
from app.automation.playwright_services import BlockedTestError
from app.database.base import utc_now
from app.database.session import SessionLocal
from app.models.execution import TestResult, TestRun
from app.models.project import Project
from app.models.test_case import TestCase
from app.models.user import User


def _start_action_test_server():
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            if self.path == "/download.txt":
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Disposition", 'attachment; filename="report.txt"')
                self.end_headers()
                self.wfile.write(b"Sample download payload")
                return

            if self.path == "/popup-page":
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<html><head><title>Popup Window</title></head><body>Popup OK</body></html>")
                return

            if self.path == "/frame-child":
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(
                    b"<html><body><button id='frame-btn' onclick=\"document.getElementById('fmsg').textContent='Frame Clicked'\">Click Frame</button>"
                    b"<div id='fmsg'>Idle</div></body></html>"
                )
                return

            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(
                b"""<html><head><title>Action Engine App</title></head><body>
                <!-- 1 & 2. Login -->
                <section id="login-sec">
                  <label for="login-email">Email</label><input id="login-email" type="email" />
                  <label for="login-pass">Password</label><input id="login-pass" type="password" />
                  <button id="login-btn" onclick="doLogin()">Sign In</button>
                  <div id="login-msg"></div>
                </section>

                <!-- 3 & 4. Form validation & multi-step -->
                <section id="form-sec">
                  <input id="agree" type="checkbox" onchange="document.getElementById('step1-next').disabled = !this.checked" />
                  <button id="step1-next" disabled onclick="document.getElementById('step2').style.display='block'">Continue</button>
                  <div id="step2" style="display:none">
                    <select id="dyn-select"><option value="a">Alpha</option><option value="b">Beta</option></select>
                    <span id="step2-status">Step 2 Active</span>
                  </div>
                </section>

                <!-- 6. Modal -->
                <button id="open-modal" onclick="document.getElementById('modal').style.display='block'">Open Modal</button>
                <div id="modal" style="display:none">Modal Content</div>

                <!-- 7. Responsive nav -->
                <nav id="desktop-nav"><a href="#home">Desktop Home</a></nav>
                <button id="mobile-menu-btn" style="display:none">Menu</button>

                <!-- 8. Self-healing target -->
                <button data-testid="save-profile-v2" aria-label="Save Profile Changes">Save Profile</button>

                <!-- 9. Duplicate visible controls -->
                <button class="dup-btn">Dup 1</button>
                <button class="dup-btn">Dup 2</button>

                <!-- 9b. Two dropdowns sharing one id, and a radio group sharing one name -->
                <select id="dup-list"><option>Select Location</option><option>Housing Board</option><option>Both</option></select>
                <select id="dup-list"><option>Select Language</option><option>English</option><option>Both</option></select>
                <input type="radio" name="trigger" value="a"><input type="radio" name="trigger" value="b">

                <!-- 10. Iframe -->
                <iframe id="child-frame" src="/frame-child"></iframe>

                <!-- 11 & 12. Dialog, Popup, Download -->
                <button id="alert-btn" onclick="alert('Confirmed!')">Trigger Alert</button>
                <button id="popup-btn" onclick="window.open('/popup-page', '_blank')">Open Popup</button>
                <a id="dl-link" href="/download.txt">Download File</a>

                <!-- 13 & 14. Delayed element & SPA navigation -->
                <button id="delay-btn" onclick="setTimeout(() => { const d = document.createElement('div'); d.id='delayed'; d.textContent='Loaded Later'; document.body.appendChild(d); }, 350)">Load Delayed</button>
                <button id="spa-btn" onclick="history.pushState({}, '', '/spa-target'); document.getElementById('spa-out').textContent='SPA Ready';">Go SPA</button>
                <div id="spa-out"></div>

                <script>
                  function doLogin() {
                    const e = document.getElementById('login-email').value;
                    const p = document.getElementById('login-pass').value;
                    document.getElementById('login-msg').textContent = (e === 'qa@test.com' && p === 'secret123') ? 'Welcome QA' : 'Invalid credentials';
                  }
                </script>
                </body></html>"""
            )

    class ThreadedServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True

    server = ThreadedServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


def _run_steps(page, base_url, steps):
    ctx = {
        "base_url": base_url,
        "allowed_domains": ["127.0.0.1"],
        "allow_local": True,
        "timeout_ms": 5000,
        "element_timeout_ms": 5000,
        "action_timeout_ms": 5000,
        "assertion_timeout_ms": 5000,
        "navigation_timeout_ms": 5000,
        "max_navigation_retries": 0,
        "secret_map": {},
        "retry_log": [],
        "responses_log": [],
        "healing_log": [],
        "downloads_log": [],
        "dialogs_log": [],
        "popups_log": [],
        "step_screenshots": [],
        "active_frame": None,
    }
    for s in steps:
        handler = FRONTEND_ACTION_REGISTRY[s["action"]]
        handler(page, s, ctx)
    return ctx


def test_action_engine_scenarios() -> None:
    server, port = _start_action_test_server()
    base = f"http://127.0.0.1:{port}"
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 720})

            # 1 & 2. Valid & Invalid Login
            _run_steps(
                page,
                base,
                [
                    {"action": "navigate", "url": "/"},
                    {"action": "fill", "label": "Email", "value": "bad@test.com"},
                    {"action": "fill", "label": "Password", "value": "wrong"},
                    {"action": "click", "selector": "#login-btn"},
                    {"action": "assert_text", "selector": "#login-msg", "expected_text": "Invalid credentials"},
                    {"action": "clear", "label": "Email"},
                    {"action": "fill", "label": "Email", "value": "qa@test.com"},
                    {"action": "fill", "label": "Password", "value": "secret123"},
                    {"action": "click", "selector": "#login-btn"},
                    {"action": "assert_text", "selector": "#login-msg", "expected_text": "Welcome QA"},
                ],
            )

            # 3, 4, 5, 6. Form validation, disabled/enabled, multi-step, dropdown, modal
            _run_steps(
                page,
                base,
                [
                    {"action": "assert_disabled", "selector": "#step1-next"},
                    {"action": "check", "selector": "#agree"},
                    {"action": "assert_checked", "selector": "#agree"},
                    {"action": "assert_enabled", "selector": "#step1-next"},
                    {"action": "click", "selector": "#step1-next"},
                    {"action": "assert_visible", "selector": "#step2"},
                    {"action": "select_option", "selector": "#dyn-select", "value": "b"},
                    {"action": "click", "selector": "#open-modal"},
                    {"action": "assert_visible", "selector": "#modal"},
                ],
            )

            # 7. Responsive check
            _run_steps(
                page,
                base,
                [
                    {"action": "check_responsive", "viewport_width": 390, "viewport_height": 844},
                    {"action": "check_responsive", "viewport_width": 1280, "viewport_height": 720},
                ],
            )

            # 8. Self-healing when selector changed + broken selector blocked
            heal_ctx = _run_steps(
                page,
                base,
                [
                    {
                        "action": "click",
                        "selector": "#old-save-profile-btn",
                        "target_description": "Save Profile Changes",
                    }
                ],
            )
            assert len(heal_ctx["healing_log"]) == 1
            assert heal_ctx["healing_log"][0]["healed_locator"] == "test_id=save-profile-v2"

            with pytest.raises(BlockedTestError):
                _run_steps(
                    page,
                    base,
                    [
                        {
                            "action": "click",
                            "selector": "#nonexistent-xyz",
                            "target_description": "Nonexistent Control XYZ",
                            "timeout_ms": 800,
                        }
                    ],
                )

            # 9. Duplicate visible selectors rejected cleanly
            with pytest.raises(BlockedTestError, match="Ambiguous locator"):
                _run_steps(page, base, [{"action": "click", "selector": ".dup-btn"}])
            _run_steps(page, base, [{"action": "assert_element_count", "selector": ".dup-btn", "expected_count": 2}])

            # 9b. The dropdown that offers the choice is used; a group counts as visible; nothing else is guessed
            _run_steps(page, base, [{"action": "select", "selector": "select#dup-list", "value": "English"}])
            chosen = page.locator("select#dup-list").evaluate_all("els => els.map((e) => e.value)")
            assert chosen == ["Select Location", "English"]
            for wanted in ("Both", "Not offered"):
                with pytest.raises(BlockedTestError, match="Ambiguous locator"):
                    _run_steps(page, base, [{"action": "select", "selector": "select#dup-list", "value": wanted}])
            _run_steps(page, base, [{"action": "assert_visible", "selector": 'input[name="trigger"]'}])
            with pytest.raises(BlockedTestError, match="Ambiguous locator"):
                _run_steps(page, base, [{"action": "click", "selector": 'input[name="trigger"]'}])

            # 10. Iframe switching
            _run_steps(
                page,
                base,
                [
                    {"action": "switch_frame", "frame_selector": "#child-frame"},
                    {"action": "click", "selector": "#frame-btn"},
                    {"action": "assert_text", "selector": "#fmsg", "expected_text": "Frame Clicked"},
                    {"action": "switch_frame", "frame_selector": "main"},
                ],
            )

            # 11 & 12. Dialog, Popup, Download
            ev_ctx = _run_steps(
                page,
                base,
                [
                    {"action": "handle_dialog", "dialog_action": "accept"},
                    {"action": "click", "selector": "#alert-btn"},
                    {"action": "handle_popup", "selector": "#popup-btn"},
                    {"action": "download_file", "selector": "#dl-link"},
                ],
            )
            assert ev_ctx["dialogs_log"][0]["message"] == "Confirmed!"
            assert ev_ctx["popups_log"][0]["title"] == "Popup Window"
            assert ev_ctx["downloads_log"][0]["suggested_filename"] == "report.txt"

            # 13 & 14. Delayed element & SPA navigation
            _run_steps(
                page,
                base,
                [
                    {"action": "click", "selector": "#delay-btn"},
                    {"action": "wait_for_text", "expected_text": "Loaded Later"},
                    {"action": "click", "selector": "#spa-btn"},
                    {"action": "wait_for_url", "expected_pattern": "/spa-target"},
                    {"action": "assert_url", "expected_pattern": "/spa-target"},
                ],
            )

            browser.close()
    finally:
        server.shutdown()
        server.server_close()


def test_execution_isolation_and_browser_crash_continuation() -> None:
    """Verify one failing/crashing test does not prevent subsequent tests in FrontendExecutor."""
    server, port = _start_action_test_server()
    base = f"http://127.0.0.1:{port}"
    db = SessionLocal()
    project_id = None
    try:
        user = db.query(User).order_by(User.id.asc()).first()
        project = Project(
            owner_id=user.id,
            name="Action Isolation Suite",
            base_url=base,
            allowed_domains=["127.0.0.1"],
            environment_type="staging",
        )
        db.add(project)
        db.commit()
        db.refresh(project)
        project_id = project.id

        now = utc_now()
        tc_fail = TestCase(
            project_id=project_id,
            module_type="frontend",
            title="Deterministic Assertion Failure",
            description="Verifies deterministic title failure is isolated.",
            category="functional",
            severity="medium",
            target_identifier="/",
            structured_definition={
                "test_case_id": "FE-901",
                "start_url": "/",
                "steps": [{"action": "assert_title", "expected_text": "Wrong Title"}],
                "checks": {"fail_on_console_error": False, "fail_on_network_5xx": False},
            },
            expected_result="Title matches",
            approval_status="approved",
            approved_by=user.id,
            approved_at=now,
        )
        tc_pass = TestCase(
            project_id=project_id,
            module_type="frontend",
            title="Subsequent Passing Test",
            description="Verifies subsequent test still runs and passes.",
            category="functional",
            severity="high",
            target_identifier="/",
            structured_definition={
                "test_case_id": "FE-902",
                "start_url": "/",
                "steps": [{"action": "assert_title", "expected_text": "Action Engine App"}],
                "checks": {"fail_on_console_error": False, "fail_on_network_5xx": False},
            },
            expected_result="Title matches",
            approval_status="approved",
            approved_by=user.id,
            approved_at=now,
        )
        db.add_all([tc_fail, tc_pass])
        db.commit()
        db.refresh(tc_fail)
        db.refresh(tc_pass)

        run = TestRun(
            project_id=project_id,
            module_type="frontend",
            browser="chromium",
            viewport_width=1280,
            viewport_height=720,
            status="queued",
            total_tests=2,
            created_by=user.id,
        )
        db.add(run)
        db.commit()
        db.refresh(run)

        FrontendExecutor(db).execute_run(run, project, [tc_fail, tc_pass], allow_local=True)
        assert run.status == "completed"
        assert run.passed_tests == 1
        assert run.failed_tests == 1
        # The timeline of a recording needs to know when each step began.
        for result in db.query(TestResult).filter_by(test_run_id=run.id):
            timing = result.response_snapshot["timing_breakdown"]
            assert datetime.fromisoformat(timing["started_at"])
            begins = [t["at_ms"] for t in timing["step_timings"]]
            assert begins and begins == sorted(begins) and begins[0] >= 0
            for one, following in zip(timing["step_timings"], begins[1:]):
                assert following >= one["at_ms"] + one["duration_ms"] - 1  # both are rounded down
    finally:
        if project_id is not None:
            proj = db.query(Project).filter(Project.id == project_id).first()
            if proj is not None:
                db.delete(proj)
                db.commit()
        db.close()
        server.shutdown()
        server.server_close()
