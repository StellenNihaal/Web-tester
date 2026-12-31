"""Saved browser scenarios run their own steps (requires web_tester_test).

Every test here is live: scenarios are saved through the persistence bridge, dispatched as a capability
job, and executed by the worker with the real FrontendExecutor (headless Chromium) or ApiExecutor
against a local HTTP server. Nothing is mocked.
"""

import threading
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from app.config import settings
from app.database.base import utc_now
from app.database.session import SessionLocal
from app.models.auth_profile import AuthProfile
from app.models.execution import TestRun
from app.models.project import Project
from app.models.reporting import BugReport
from app.models.test_case import TestCase
from app.security.credential_vault import encrypt_credentials
from app.automation import frontend_executor
from app.security.execution_policy import ExecutionLimits
from app.services.test_review import TestReviewService
from app.testing_library import (
    ExpectedResult,
    FunctionalTestCase,
    FunctionalTestCasePersistenceBridge,
    TestStep,
    UnifiedTestPlan,
    functional_case_from_frontend,
)
from app.workers.jobs_worker import execute_capability_plan_job_sync
from test_chunk11_6_case_mapping_isolation import (  # noqa: F401  (db and env are fixtures)
    PLAN_ID,
    add_case,
    db,
    dispatch,
    env,
    item,
    ref,
    scenario,
    state,
)

pytestmark = pytest.mark.usefixtures("require_test_database")

USERNAME, PASSWORD = "qa-user", "local-site-pass"

PAGES = {
    "/": "<h1>Home</h1>",
    "/login": """<h1>Sign in</h1><form method="post" action="/login">
        <input id="user" name="user"><input id="password" name="password" type="password">
        <button id="submit">Sign in</button></form>""",
    "/dashboard": "<h1>Dashboard</h1>",
    # Reports each interaction to the server, so the order of the browser's actions can be checked.
    "/contact": """<h1>Contact</h1><input id="name"><input id="email"><input id="agree" type="checkbox">
        <button id="send">Send</button><p id="result"></p>
        <script>
          const log = [];
          for (const [id, ev] of [["name","input"],["email","input"],["agree","change"],["send","click"]])
            document.getElementById(id).addEventListener(ev, e => log.push(id + "=" + (e.target.value || "")));
          document.getElementById("send").addEventListener("click", () => {
            document.getElementById("result").textContent = "Thanks " + document.getElementById("name").value;
            fetch("/log", {method: "POST", body: log.join("|")});
          });
        </script>""",
    # The message disappears by itself.
    "/toast": """<h1>Toast</h1><input id="name"><button id="save">Save</button><p id="msg"></p>
        <script>
          document.getElementById("save").addEventListener("click", () => {
            const msg = document.getElementById("msg");
            msg.textContent = "Saved";
            setTimeout(() => { msg.textContent = ""; }, 2300);
          });
        </script>""",
    # Saves in the browser and reports every saved value.
    "/settings": """<h1>Settings</h1><input id="arabic" type="checkbox"><button id="save">Save</button>
        <script>
          const box = document.getElementById("arabic");
          box.checked = localStorage.getItem("arabic") !== "false";
          document.getElementById("save").addEventListener("click", () => {
            localStorage.setItem("arabic", box.checked);
            fetch("/log", {method: "POST", body: String(box.checked)});
          });
        </script>""",
}


@pytest.fixture()
def site(db, env, monkeypatch, tmp_path):
    """Local website; the project points at it and evidence goes to a temporary folder."""

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status, body="", **headers):
            data = f"<html><head><title>Site {self.path}</title></head><body>{body}</body></html>".encode()
            self.send_response(status)
            for k, v in {"Content-Type": "text/html", "Content-Length": str(len(data)), **headers}.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            path = urlsplit(self.path).path
            if path != "/favicon.ico":
                self.server.visited.append(path)
            if path == "/moved":
                return self._send(302, Location="/")
            if path == "/admin":
                return self._send(403, "<h1>Forbidden</h1>")
            if path in ("/health", "/favicon.ico"):
                return self._send(200, "ok")
            return self._send(200, PAGES[path]) if path in PAGES else self._send(404, "<h1>Not found</h1>")

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
            if self.path == "/log":
                self.server.log.append(body)
                return self._send(200)
            form = parse_qs(body)
            self.server.logins.append(form)
            ok = form.get("user") == [USERNAME] and form.get("password") == [PASSWORD]
            return self._send(303, Location="/dashboard" if ok else "/login")

        def log_message(self, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.visited, server.log, server.logins = [], [], []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(settings, "STORAGE_DIR", str(tmp_path))
    # Missing elements are waited for; the local pages render at once, so there is no need for 15 seconds.
    monkeypatch.setattr(
        "app.automation.frontend_executor.ExecutionLimits",
        partial(ExecutionLimits, element_timeout_ms=1500, action_timeout_ms=1500, assertion_timeout_ms=1500),
    )
    server.base = f"http://127.0.0.1:{server.server_address[1]}"
    project = db.get(Project, env.project_id)
    project.base_url = project.api_base_url = server.base
    db.commit()
    yield server
    server.shutdown()
    server.server_close()


def step(number: int, action: str, target: str | None = None, **fields) -> TestStep:
    fields.setdefault("scope", "frontend")
    return TestStep(
        step_number=number, action=action, target=target,
        description=f"{action} step", expected_outcome="Step succeeds", **fields,
    )


def case(case_id: str, capability_id: str, *steps: TestStep, **expected) -> FunctionalTestCase:
    return scenario(case_id, capability_id).model_copy(
        update={"steps": list(steps), "expected_results": [ExpectedResult(summary="Works as designed", **expected)]}
    )


def shows(text: str, selector: str = "h1") -> dict:
    return {"action": "assert_text", "selector": selector, "expected_text": text}


def save(db, env, site, capability_id: str, *cases: FunctionalTestCase, review: bool = True) -> list[dict]:
    """Save through the bridge and approve. review=False bypasses approval checks, like rows approved earlier."""
    plan = UnifiedTestPlan(
        plan_id=PLAN_ID, project_id=env.project_id, target_url=f"{site.base}/",
        capability_items=[item(capability_id, list(cases), [])],
    )
    saved, _ = FunctionalTestCasePersistenceBridge(db).persist_plan_cases(
        plan, project_id=env.project_id, user_id=env.owner_id
    )
    raw = saved.capability_items[0].raw_scenarios
    for entry in raw:
        row = db.get(TestCase, entry["test_case_db_id"])
        assert row.approval_status == "approved"
        if review:
            TestReviewService(db).approve_test_case(row)
        else:
            row.approval_status, row.approved_by, row.approved_at = "approved", env.owner_id, utc_now()
            db.commit()
    return raw


def run_saved(db, env, capability_id, cases, raw, **overrides):
    """Dispatch and execute; returns (job state, {scenario ID: result details}) as committed."""
    (job,) = dispatch(db, env, [item(capability_id, list(cases), raw)], **overrides).dispatched_jobs
    execute_capability_plan_job_sync(job.job_id)
    results = {}
    with SessionLocal() as fresh:
        bugs = {
            b.test_result_id
            for b in fresh.query(BugReport).filter(BugReport.project_id == env.project_id)
        }
        for r in fresh.get(TestRun, job.run_id).results:
            tc = fresh.get(TestCase, r.test_case_id)
            results[tc.structured_definition["test_case_id"]] = SimpleNamespace(
                id=r.id, case_id=tc.id, status=r.status, error=r.error_description or "",
                snapshot=r.response_snapshot or {}, bug=r.id in bugs,
                steps=(r.response_snapshot or {}).get("step_results") or [],
                files=[a.file_path for a in r.artifacts], kinds={a.artifact_type for a in r.artifacts},
            )
    return state(job), results


def run(db, env, site, capability_id, *cases, review=True, **overrides):
    raw = save(db, env, site, capability_id, *cases, review=review)
    return run_saved(db, env, capability_id, cases, raw, **overrides)


def assert_inconclusive(result, *words: str) -> None:
    """Not a pass, not an application bug, and the reason is explicit."""
    assert result.status == "error"
    assert not result.bug
    for word in words:
        assert word in result.error


# --- Navigation ------------------------------------------------------------------------------


def test_saved_login_scenario_opens_login_and_signs_in(db, env, site):
    """`/login` opens `/login`; credentials come from the auth profile, never from the saved row."""
    profile = AuthProfile(
        project_id=env.project_id, name="QA", module_type="frontend", auth_type="form_login",
        login_url="/login", encrypted_credentials=encrypt_credentials({"username": USERNAME, "password": PASSWORD}),
    )
    db.add(profile)
    db.commit()
    login = case(
        "LG-1", "login_testing",
        step(1, "navigate", "/login"),
        step(2, "fill", "#user", input_data={"value": "{{AUTH_USERNAME}}"}),
        step(3, "fill", "#password", input_data={"password": "{{AUTH_PASSWORD}}"}),
        step(4, "click", "#submit"),
        expected_url_pattern="/dashboard", assertions=[shows("Dashboard")],
    )
    job, results = run(db, env, site, "login_testing", login, auth_profile_id=profile.id)

    assert site.visited == ["/login", "/dashboard"]
    assert site.logins == [{"user": [USERNAME], "password": [PASSWORD]}]
    assert results["LG-1"].status == "passed", results["LG-1"].error
    assert job == ("completed", "completed", 1, 1, 0, 0)
    assert PASSWORD not in str(results["LG-1"].snapshot)
    with SessionLocal() as fresh:
        assert PASSWORD not in str(fresh.get(TestCase, results["LG-1"].case_id).structured_definition)


def test_missing_page_is_opened_and_cannot_pass(db, env, site):
    """The original defect: this opened `/` and was recorded as passed."""
    nav = [step(1, "navigate", "/does-not-exist")]
    job, results = run(
        db, env, site, "form_testing",
        case("FE-1", "form_testing", *nav),
        case("FE-2", "form_testing", *nav, expected_url_pattern="/does-not-exist"),
        case("FE-3", "form_testing", *nav, expected_status_codes=[200]),
    )
    assert set(site.visited) == {"/does-not-exist"}
    assert_inconclusive(results["FE-1"], "/does-not-exist", "404")
    assert_inconclusive(results["FE-2"], "/does-not-exist", "404")
    assert results["FE-3"].status == "failed" and "404" in results["FE-3"].error
    assert job == ("completed", "completed", 3, 0, 1, 2)


def test_redirect_to_the_homepage_cannot_pass(db, env, site):
    job, results = run(
        db, env, site, "form_testing",
        case("FE-1", "form_testing", step(1, "navigate", "/moved"), assertions=[shows("Home")]),
        case("FE-2", "form_testing", step(1, "navigate", "/moved"), expected_url_pattern="/"),
    )
    assert_inconclusive(results["FE-1"], "/moved", "redirected")
    assert results["FE-2"].status == "passed", "a redirect home that the scenario expects is fine"


@pytest.mark.parametrize(
    "steps",
    [
        [step(1, "navigate")],
        [step(1, "navigate", "   ")],
        [step(1, "navigate", "#email")],
        [step(1, "assert_visible", "h1")],  # never says which page
    ],
    ids=["no-target", "blank-target", "selector-as-route", "no-navigation"],
)
def test_missing_route_cannot_pass(db, env, site, steps):
    job, results = run(
        db, env, site, "form_testing", case("FE-1", "form_testing", *steps, assertions=[shows("Home")]), review=False
    )
    assert_inconclusive(results["FE-1"], "route")
    assert site.visited == []
    assert job == ("completed", "completed", 1, 0, 0, 1)


# --- Steps -----------------------------------------------------------------------------------


def contact_case(case_id="FE-1", **expected) -> FunctionalTestCase:
    return case(
        case_id, "form_testing",
        step(1, "navigate", "/contact"),
        step(2, "fill", "#email", input_data={"value": "qa@example.test"}),
        step(3, "fill", "#name", input_data={"value": "Ada"}, assertions=[
            {"action": "assert_attribute", "selector": "#name", "attribute": "id", "value": "name"}]),
        step(4, "check", "#agree"),
        step(5, "click", "#send"),
        **(expected or {"assertions": [shows("Thanks Ada", "#result")]}),
    )


def test_saved_form_steps_run_in_order_with_evidence_per_step(db, env, site):
    other = case("FE-2", "form_testing", step(1, "navigate", "/login"), assertions=[shows("Sign in")])
    job, results = run(db, env, site, "form_testing", contact_case(), other)

    first, second = results["FE-1"], results["FE-2"]
    assert first.status == second.status == "passed", (first.error, second.error)
    assert site.log == ["email=qa@example.test|name=Ada|agree=on|send="]
    assert site.visited == ["/contact", "/login"]
    assert [(s["source"], s["action"], s["status"]) for s in first.steps] == [
        ("step 1", "navigate", "passed"),
        ("step 2", "fill", "passed"),
        ("step 3", "fill", "passed"),
        ("step 3 assertion 1", "assert_attribute", "passed"),
        ("step 4", "check", "passed"),
        ("step 5", "click", "passed"),
        ("expected result 1 assertion 1", "assert_text", "passed"),
    ]
    for result in (first, second):
        assert {"screenshot", "video", "trace"} <= result.kinds
        assert all(f"_result_{result.id}" in f for f in result.files)
        shots = [s["screenshot"] for s in result.steps if s.get("screenshot")]
        assert shots and all(any(f"_result_{result.id}_{label}.png" in f for f in result.files) for label in shots)


def test_a_recorded_test_is_slow_enough_to_follow_and_the_pauses_change_no_result(db, env, site, monkeypatch):
    """The short message is still read, and the pauses do not use up the time of the test."""
    monkeypatch.setattr(settings, "VIDEO_STEP_PAUSE_MS", 2500)
    monkeypatch.setattr(
        "app.automation.frontend_executor.ExecutionLimits",
        partial(ExecutionLimits, element_timeout_ms=1500, assertion_timeout_ms=1500, test_timeout_s=7),
    )
    held = []
    real_hold = frontend_executor._hold
    monkeypatch.setattr(frontend_executor, "_hold", lambda page, ms: held.append(real_hold(page, ms)) or held[-1])
    _, results = run(
        db, env, site, "form_testing",
        case("FE-1", "form_testing", step(1, "navigate", "/toast"), step(2, "fill", "#name", input_data={"value": "Ada"}),
             step(3, "click", "#save"), assertions=[shows("Saved", "#msg")]),
    )
    assert results["FE-1"].status == "passed", results["FE-1"].error
    assert sum(held) > 7


def test_typed_text_counts_only_until_it_is_sent_and_the_tools_own_label_never_counts(db, env, site):
    """A form that is only filled in shows the text inside its field; after a click the page must show it."""
    type_name = step(2, "fill", "#name", input_data={"value": "Ada"})
    contact = step(1, "navigate", "/contact")
    waits = {"action": "wait_for_text", "expected_text": "Never on the page", "timeout_ms": 1000}
    _, results = run(
        db, env, site, "form_testing",
        case("FE-1", "form_testing", contact, type_name, assertions=[shows("Ada", "body")]),
        case("FE-2", "form_testing", contact, type_name, step(3, "click", "#agree"), assertions=[shows("Ada", "body")]),
        case("FE-3", "form_testing", contact, assertions=[waits]),
    )
    assert results["FE-1"].status == "passed", results["FE-1"].error
    assert results["FE-2"].status == "failed"
    assert results["FE-3"].status != "passed", "the label that the tool draws for the video was found"


def test_failed_assertion_is_recorded_and_later_cases_still_run(db, env, site):
    wrong = contact_case("FE-1", assertions=[shows("Goodbye", "#result"), shows("Contact")])
    right = contact_case("FE-2")
    job, results = run(db, env, site, "form_testing", wrong, right)

    assert job == ("completed", "completed", 2, 1, 1, 0)
    failed = results["FE-1"]
    assert failed.status == "failed" and failed.bug
    assert "Goodbye" in failed.error
    assert [s["status"] for s in failed.steps[-3:]] == ["passed", "failed", "passed"]
    assert "Goodbye" in failed.steps[-2]["error"]
    assert failed.steps[-2]["screenshot"] == "failure"
    assert any(f"_result_{failed.id}_failure.png" in f for f in failed.files)
    assert results["FE-2"].status == "passed" and not results["FE-2"].bug


@pytest.mark.parametrize(
    ("bad_step", "words"),
    [
        (step(2, "submit_everything", "#send"), ["Unsupported action", "submit_everything"]),
        (step(2, "click"), ["selector"]),
        (step(2, "click", "#not-on-the-page"), ["#not-on-the-page", "does not exist"]),
        (step(2, "fill", "#email"), ["value"]),
        (step(2, "fill", "#email", input_data={"email": "a", "name": "b"}), ["email", "name"]),
        (step(2, "fill", "#email", input_data={"value": "{{NOT_CONFIGURED}}"}), ["{{NOT_CONFIGURED}}"]),
    ],
    ids=["unsupported", "no-selector", "unknown-selector", "no-value", "ambiguous-input", "no-secret"],
)
def test_step_that_cannot_run_as_saved_cannot_pass(db, env, site, bad_step, words):
    broken = case(
        "FE-1", "form_testing", step(1, "navigate", "/contact"), bad_step, assertions=[shows("Contact")]
    )
    job, results = run(db, env, site, "form_testing", broken, contact_case("FE-2"), review=False)
    assert_inconclusive(results["FE-1"], *words)
    assert results["FE-2"].status == "passed"
    assert job == ("completed", "completed", 2, 1, 0, 1)


def test_saved_security_scenario_keeps_its_browser_actions(db, env, site):
    denied = case("SEC-1", "security_testing", step(1, "navigate", "/admin"), expected_status_codes=[401, 403])
    exposed = case("SEC-2", "security_testing", step(1, "navigate", "/dashboard"), expected_status_codes=[401, 403])
    masked = case(
        "SEC-3", "security_testing",
        step(1, "navigate", "/login"),
        step(2, "fill", "#password", input_data={"value": "<b>probe</b>"}),
        assertions=[{"action": "assert_attribute", "selector": "#password", "attribute": "type", "value": "password"}],
    )
    job, results = run(db, env, site, "security_testing", denied, exposed, masked)
    assert site.visited == ["/admin", "/dashboard", "/login"]
    assert results["SEC-1"].status == "passed", results["SEC-1"].error
    assert results["SEC-2"].status == "failed" and "200" in results["SEC-2"].error
    assert results["SEC-3"].status == "passed", results["SEC-3"].error
    assert [s["action"] for s in results["SEC-3"].steps] == ["navigate", "fill", "assert_attribute"]
    assert job == ("completed", "completed", 3, 2, 1, 0)


# --- Assertions ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("expected", "words"),
    [
        ({}, ["no executable assertion"]),
        ({"assertions": [{"action": "assert_text", "selector": "h1"}]}, ["expected text"]),
        ({"assertions": [{"action": "looks_nice"}]}, ["Unsupported", "looks_nice"]),
        ({"assertions": [{"note": "should be fast"}]}, ["note"]),
    ],
    ids=["none", "nothing-to-compare", "unsupported", "unknown-format"],
)
def test_required_assertions_must_really_run(db, env, site, expected, words):
    job, results = run(
        db, env, site, "form_testing",
        case("FE-1", "form_testing", step(1, "navigate", "/contact"), **expected),
    )
    assert_inconclusive(results["FE-1"], *words)


# --- Compatibility ---------------------------------------------------------------------------


def test_legacy_generated_form_and_api_rows_still_run(db, env, site):
    """TestGeneratorService rows: executor-format steps and no capability or plan label."""
    unlabelled = {"capability_id": None, "plan_id": None, "functional_case_id": None}
    form, api = scenario("FE-001", "form_testing"), scenario("BE-001", "api_testing")
    form_id = add_case(db, env, form, **unlabelled, start_url="/contact", steps=[
        {"action": "fill", "selector": "#name", "value": "Ada"},
        {"action": "click", "selector": "#send"},
        {"action": "assert_text", "selector": "#result", "expected_text": "Thanks Ada"},
    ], checks={"fail_on_console_error": True, "fail_on_network_5xx": True})
    api_id = add_case(
        db, env, api, **unlabelled,
        request={"method": "GET", "path": "/health"}, assertions={"expected_status_codes": [200]},
    )
    _, form_results = run_saved(db, env, "form_testing", [form], [ref(form_id)])
    assert form_results["FE-001"].status == "passed", form_results["FE-001"].error
    assert site.visited == ["/contact"]
    _, api_results = run_saved(db, env, "api_testing", [api], [ref(api_id)])
    assert api_results["BE-001"].status == "passed"


@pytest.mark.parametrize("wrong_check", [False, True])
def test_a_changed_setting_is_saved_checked_and_put_back(db, env, site, wrong_check):
    fc = scenario("FE-001", "form_testing")
    row_id = add_case(
        db, env, fc, capability_id=None, plan_id=None, functional_case_id=None, start_url="/settings",
        steps=[
            {"action": "navigate", "url": "/settings"},
            {"action": "toggle", "selector": "#arabic"},
            {"action": "click", "selector": "#save"},
            {"action": "navigate", "url": "/settings"},
            {"action": "assert_value", "selector": "#arabic"},
            *([{"action": "assert_text", "selector": "h1", "expected_text": "Not there"}] if wrong_check else []),
            {"action": "restore_value", "selector": "#arabic"},
            {"action": "click", "selector": "#save"},
            {"action": "navigate", "url": "/settings"},
            {"action": "assert_value", "selector": "#arabic"},
        ],
    )
    _, results = run_saved(db, env, "form_testing", [fc], [ref(row_id)])
    result = results["FE-001"]
    assert result.status == ("failed" if wrong_check else "passed"), result.error
    assert site.log == ["false", "true"]  # also after the failure, the old setting is saved again
    assert result.snapshot.get("settings_put_back") is (True if wrong_check else None)


def test_row_saved_before_the_fix_runs_its_own_steps(db, env, site):
    """Approved rows are not rewritten; the old step format is translated when it runs."""
    fc = contact_case()
    old_steps = [
        {
            "step_number": s.step_number, "action": s.action, "scope": s.scope, "target": s.target,
            "selector": s.target, "input_data": s.input_data, "expected_outcome": s.expected_outcome,
        }
        for s in fc.steps
    ]
    row_id = add_case(
        db, env, fc, steps=old_steps, start_url=f"{site.base}/", functional_scenario=fc.model_dump(mode="json")
    )
    _, results = run_saved(db, env, "form_testing", [fc], [ref(row_id)])
    assert results["FE-1"].status == "passed", results["FE-1"].error
    assert site.visited == ["/contact"]
    assert "step 3 assertion 1" in [s["source"] for s in results["FE-1"].steps]
    with SessionLocal() as fresh:
        assert fresh.get(TestCase, row_id).structured_definition["steps"] == old_steps


def test_generated_form_case_saved_through_the_bridge_keeps_every_field(db, env, site):
    """Generator output converted to a functional scenario must not lose locators or expected values."""
    fc = functional_case_from_frontend(
        {
            "test_case_id": "FE-001", "title": "Contact form", "description": "Send the contact form",
            "category": "functional", "target_route": "/contact",
            "steps": [
                {"action": "navigate", "url": "/contact"},
                {"action": "fill", "selector": "#name", "value": "Ada"},
                {"action": "click", "role": "button", "name": "Send"},
                {"action": "assert_text", "selector": "#result", "expected_text": "Thanks Ada"},
                {"action": "assert_url", "expected_pattern": "/contact"},
            ],
            "expected_result": "A thank-you message appears",
        },
        capability_id="form_testing",
    )
    _, results = run(db, env, site, "form_testing", fc)
    assert results["FE-001"].status == "passed", results["FE-001"].error
    assert site.log == ["name=Ada|send="]
