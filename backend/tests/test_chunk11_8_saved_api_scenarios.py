"""Saved API scenarios send their own request (requires web_tester_test).

Every test here is live: scenarios are saved through the persistence bridge, dispatched as a capability
job, and executed by the worker with the real ApiExecutor, which sends real HTTP requests to a local
server. Nothing is mocked. The server records exactly what it received.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import pytest

from app.database.session import SessionLocal
from app.models.auth_profile import AuthProfile
from app.models.execution import TestResult, TestRun
from app.models.project import Project
from app.models.test_case import TestCase
from app.schemas.test_review import TestCaseUpdate
from app.security.credential_vault import encrypt_credentials
from app.security.execution_policy import ExecutionPolicyError
from app.services.test_review import TestReviewService
from app.services.test_validator import TestValidationError
from app.testing_library import (
    ExpectedResult,
    FunctionalTestCase,
    FunctionalTestCasePersistenceBridge,
    TestStep,
    UnifiedTestPlan,
    functional_case_from_backend,
)
from app.testing_library.scenario_model import TestDependency
from app.workers.backend_worker import execute_backend_run_sync
from test_chunk11_6_case_mapping_isolation import (  # noqa: F401  (db and env are fixtures)
    PLAN_ID,
    add_case,
    db,
    dispatch,
    env,
    item,
    ref,
    scenario,
)
from test_chunk11_7_saved_browser_scenarios import assert_inconclusive, run, run_saved, save

pytestmark = pytest.mark.usefixtures("require_test_database")

USERNAME, PASSWORD, TOKEN, ISSUED = "qa-user", "local-api-pass", "profile-token-7731", "issued-token-9f3c"


@pytest.fixture()
def site(db, env):
    """Local API. `/` answers 200, so any request that falls back to it would look successful."""

    class Handler(BaseHTTPRequestHandler):
        def _send(self, status, payload=None, **headers):
            data = b"" if payload is None else json.dumps(payload).encode()
            self.send_response(status)
            for k, v in {"Content-Type": "application/json", "Content-Length": str(len(data)), **headers}.items():
                self.send_header(k.replace("_", "-"), v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)

        def _handle(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
            self.server.received.append(
                {"method": self.command, "url": self.path, "headers": dict(self.headers), "body": raw}
            )
            path = urlsplit(self.path).path
            if path in ("/", "/health"):
                return self._send(200, {"home": True})
            if path == "/api/login":
                try:
                    body = json.loads(raw)
                except ValueError:
                    return self._send(400, {"error": "malformed"})
                if body.get("username") == USERNAME and body.get("password") == PASSWORD:
                    return self._send(200, {"token": ISSUED, "user": {"name": USERNAME, "id": 7}},
                                      Set_Cookie="sid=cookie-value-55; HttpOnly")
                return self._send(401, {"error": "invalid_credentials"})
            if path == "/api/me":
                given = self.headers.get("Authorization")
                if given == f"Bearer {TOKEN}" or "sid=cookie-value-55" in (self.headers.get("Cookie") or ""):
                    return self._send(200, {"name": USERNAME, "note": f"you sent {given}"})
                return self._send(401, {"error": "unauthenticated"})
            if path.startswith("/api/items"):
                return self._send(200, {"items": [{"id": 1}], "total": 1}, X_Page="2")
            if path == "/moved":
                return self._send(302, None, Location="/")
            if path == "/admin":
                return self._send(403, {"error": "forbidden"})
            if path == "/api/fail":
                return self._send(500, {"items": []})
            return self._send(404, {"error": "not_found"})

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_HEAD = _handle

        def log_message(self, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.received = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.base = f"http://127.0.0.1:{server.server_address[1]}"
    project = db.get(Project, env.project_id)
    project.base_url = project.api_base_url = server.base
    db.commit()
    yield server
    server.shutdown()
    server.server_close()


def sent(site) -> list[tuple[str, str]]:
    return [(r["method"], r["url"]) for r in site.received]


def call(number: int, method: str | None, path: str | None, **fields) -> TestStep:
    fields.setdefault("action", "api_request")
    return TestStep(
        step_number=number, scope="backend", endpoint_method=method, target=path,
        description="API step", expected_outcome="Step succeeds", **fields,
    )


def api(case_id: str, *steps: TestStep, capability_id="api_testing", destructive=False, deps=(), **expected):
    return scenario(case_id, capability_id, "backend").model_copy(
        update={
            "steps": list(steps),
            "expected_results": [ExpectedResult(summary="Works as designed", **expected)],
            "is_destructive": destructive,
            "dependencies": list(deps),
        }
    )


def ok(case_id="API-9", **kwargs) -> FunctionalTestCase:
    return api(case_id, call(1, "GET", "/api/items"), expected_status_codes=[200], **kwargs)


def row_of(result) -> TestResult:
    with SessionLocal() as fresh:
        row = fresh.get(TestResult, result.id)
        fresh.expunge(row)
        return row


def definition_of(case_id: int) -> dict:
    with SessionLocal() as fresh:
        return fresh.get(TestCase, case_id).structured_definition


def add_profile(db, env, auth_type: str, **credentials) -> int:
    profile = AuthProfile(
        project_id=env.project_id, name=f"QA {auth_type}", module_type="backend", auth_type=auth_type,
        encrypted_credentials=encrypt_credentials(credentials),
    )
    db.add(profile)
    db.commit()
    return profile.id


# --- Endpoint and method ---------------------------------------------------------------------


def test_saved_login_scenario_requests_login_exactly_as_saved(db, env, site):
    """Endpoint, method and JSON body arrive unchanged; credentials come from the auth profile."""
    login = api(
        "API-1",
        call(1, "POST", "/api/login", input_data={
            "headers": {"X-Trace": "t-1"},
            "body": {"username": "{{AUTH_USERNAME}}", "password": "{{AUTH_PASSWORD}}", "remember": True, "ttl": None},
        }),
        expected_status_codes=[200], assertions=[{"required_json_keys": ["token", "user"]}],
    )
    profile_id = add_profile(db, env, "basic", username=USERNAME, password=PASSWORD)
    job, results = run(db, env, site, "api_testing", login, auth_profile_id=profile_id)

    assert sent(site) == [("POST", "/api/login")]
    (request,) = site.received
    assert json.loads(request["body"]) == {
        "username": USERNAME, "password": PASSWORD, "remember": True, "ttl": None,
    }
    assert request["headers"]["Content-Type"] == "application/json" and request["headers"]["X-Trace"] == "t-1"
    assert results["API-1"].status == "passed", results["API-1"].error
    assert job == ("completed", "completed", 1, 1, 0, 0)

    saved = definition_of(results["API-1"].case_id)
    assert saved["request"]["body"]["password"] == "{{AUTH_PASSWORD}}"
    assert (saved["capability_id"], saved["plan_id"], saved["functional_case_id"]) == ("api_testing", PLAN_ID, "API-1")
    row = row_of(results["API-1"])
    evidence = str(row.redacted_request) + str(row.response_snapshot) + str(row.actual_result) + str(saved)
    for secret in (PASSWORD, ISSUED, "cookie-value-55"):
        assert secret not in evidence
    assert row.redacted_request["method"] == "POST" and row.redacted_request["url"] == f"{site.base}/api/login"


def test_missing_endpoint_path_is_never_replaced_by_the_root(db, env, site):
    """The original defect: these requested `GET /`, which answered 200, and were recorded as passed."""
    gone = call(1, "GET", "/does-not-exist")
    job, results = run(
        db, env, site, "api_testing",
        api("API-1", gone, expected_status_codes=[200]),
        api("API-2", gone, expected_status_codes=[404]),
        api("API-3", gone, assertions=[{"required_json_keys": ["error"]}]),
        api("API-4", gone),
        review=False,
    )
    assert set(sent(site)) == {("GET", "/does-not-exist")}
    assert results["API-1"].status == "failed" and results["API-1"].bug
    assert "404" in results["API-1"].error
    assert results["API-2"].status == "passed", "a 404 that the scenario expects is fine"
    assert_inconclusive(results["API-3"], "404")
    assert_inconclusive(results["API-4"], "assertion")
    assert job == ("completed", "completed", 4, 1, 1, 2)


def test_http_methods_are_preserved(db, env, site):
    methods = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"]
    raw = None
    cases = [
        api(f"API-{i}", call(1, m, f"/api/items/{i}"), destructive=m == "DELETE", expected_status_codes=[200])
        for i, m in enumerate(methods)
    ]
    raw = save(db, env, site, "api_testing", *cases, review=False)
    job, results = run_saved(db, env, "api_testing", cases, raw, confirm_destructive=True)
    assert sent(site) == [(m, f"/api/items/{i}") for i, m in enumerate(methods)]
    assert job == ("completed", "completed", 7, 7, 0, 0)


def test_delete_step_is_saved_as_destructive_even_if_the_scenario_does_not_say_so(db, env, site):
    unflagged = api("API-1", call(1, "DELETE", "/api/items/1"), expected_status_codes=[200])
    (entry,) = save(db, env, site, "api_testing", unflagged, review=False)
    assert db.get(TestCase, entry["test_case_db_id"]).is_destructive is True
    with pytest.raises(ExecutionPolicyError):
        run_saved(db, env, "api_testing", [unflagged], [entry])
    assert site.received == []


def test_query_path_parameters_and_headers_are_preserved(db, env, site):
    fc = api(
        "API-1",
        call(1, "GET", "/api/items/{item_id}/tags/{tag}?expand=owner", input_data={
            "path_params": {"item_id": 42, "tag": "a b/c"},
            "query_params": {"page": 2, "active": True, "sort": ["name", "-id"], "q": "x&y=z"},
            "headers": {"X-Client": "qa", "Accept-Language": "nl"},
        }),
        expected_status_codes=[200], assertions=[{"expected_headers": {"X-Page": "2"}}],
    )
    _, results = run(db, env, site, "api_testing", fc)
    assert results["API-1"].status == "passed", results["API-1"].error
    assert sent(site) == [
        ("GET", "/api/items/42/tags/a%20b%2Fc?expand=owner&page=2&active=true&sort=name&sort=-id&q=x%26y%3Dz")
    ]
    headers = site.received[0]["headers"]
    assert headers["X-Client"] == "qa" and headers["Accept-Language"] == "nl"


@pytest.mark.parametrize(
    ("fields", "content_type", "body"),
    [
        ({"body": {"a": "1", "b": ["x", "y"]}, "content_type": "application/x-www-form-urlencoded"},
         "application/x-www-form-urlencoded", "a=1&b=x&b=y"),
        ({"body": '{"broken": ', "content_type": "application/json"}, "application/json", '{"broken": '),
        ({"body": "<a/>", "headers": {"Content-Type": "application/xml"}}, "application/xml", "<a/>"),
        ({"body": [1, {"b": None}]}, "application/json", '[1, {"b": null}]'),
    ],
    ids=["form", "malformed-json-text", "xml", "json-array"],
)
def test_request_body_and_content_type_are_preserved(db, env, site, fields, content_type, body):
    fc = api("API-1", call(1, "POST", "/api/items", input_data=fields), expected_status_codes=[200])
    _, results = run(db, env, site, "api_testing", fc)
    assert results["API-1"].status == "passed", results["API-1"].error
    assert site.received[0]["headers"]["Content-Type"] == content_type
    assert site.received[0]["body"] == body


# --- Authentication --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "headers",
    [None, {"Authorization": "{{AUTH_HEADER}}"}, {"Authorization": "Bearer {{AUTH_BEARER_TOKEN}}"}],
    ids=["profile-only", "auth-header", "bearer-token"],
)
def test_authentication_references_resolve_without_exposing_secrets(db, env, site, headers):
    """The server echoes the token back, so the stored response has to be cleaned too."""
    fc = api(
        "API-1", call(1, "GET", "/api/me", input_data={"headers": headers} if headers else {}),
        expected_status_codes=[200], assertions=[{"required_json_keys": ["name"]}],
        deps=[TestDependency(dependency_type="auth_profile", target_id="QA")],
    )
    profile_id = add_profile(db, env, "bearer", token=TOKEN)
    _, results = run(db, env, site, "api_testing", fc, auth_profile_id=profile_id)
    assert results["API-1"].status == "passed", results["API-1"].error
    assert site.received[0]["headers"]["Authorization"] == f"Bearer {TOKEN}"
    row = row_of(results["API-1"])
    assert TOKEN not in str(row.redacted_request) + str(row.response_snapshot)
    assert "you sent" in row.response_snapshot["body"]["note"]
    if headers:
        assert definition_of(row.test_case_id)["request"]["headers"] == headers


def test_a_single_request_that_should_be_refused_goes_without_the_login(db, env, site):
    """Otherwise "without a login it answers 401" would always fail as soon as a login is saved."""
    profile_id = add_profile(db, env, "bearer", token=TOKEN)
    _, results = run(
        db, env, site, "api_testing",
        api("API-1", call(1, "GET", "/api/me"), expected_status_codes=[401]),
        api("API-2", call(1, "GET", "/api/me"), expected_status_codes=[200]),
        api("API-3", call(1, "GET", "/admin"), expected_status_codes=[403]),
        auth_profile_id=profile_id,
    )
    assert [results[k].status for k in ("API-1", "API-2", "API-3")] == ["passed"] * 3
    assert [r["headers"].get("Authorization") for r in site.received] == [None, f"Bearer {TOKEN}", f"Bearer {TOKEN}"]
    assert "Authorization" not in str(row_of(results["API-1"]).redacted_request)


def test_api_key_in_the_query_is_sent_but_not_stored(db, env, site):
    profile_id = add_profile(db, env, "api_key", key_name="k", api_key=TOKEN, location="query")
    _, results = run(db, env, site, "api_testing", ok("API-1"), auth_profile_id=profile_id)
    assert results["API-1"].status == "passed", results["API-1"].error
    assert sent(site) == [("GET", f"/api/items?k={TOKEN}")]
    row = row_of(results["API-1"])
    assert TOKEN not in str(row.redacted_request) and "k=" in row.redacted_request["url"]


def test_missing_authentication_cannot_pass(db, env, site):
    job, results = run(
        db, env, site, "api_testing",
        api("API-1", call(1, "GET", "/api/items", input_data={"headers": {"Authorization": "{{AUTH_HEADER}}"}}),
            expected_status_codes=[200]),
        ok("API-2", deps=[TestDependency(dependency_type="auth_profile", target_id="QA")]),
        api("API-3", call(1, "GET", "/api/items", input_data={"headers": {"X-Api-Key": "vault:prod.key"}}),
            expected_status_codes=[200]),
    )
    assert_inconclusive(results["API-1"], "AUTH_HEADER")
    assert_inconclusive(results["API-2"], "authentication profile")
    assert_inconclusive(results["API-3"], "vault:")
    assert site.received == []


# --- Assertions ------------------------------------------------------------------------------

ITEM_SCHEMA = {
    "type": "object", "required": ["items", "total"],
    "properties": {"items": {"type": "array", "items": {"type": "object", "required": ["id"]}}, "total": {"type": "integer"}},
}


def test_response_assertions_execute(db, env, site):
    get = call(1, "GET", "/api/items")
    checks = {
        "API-1": ({"json_schema": ITEM_SCHEMA, "expected_json": {"total": 1}, "body_contains": ['"items"']}, None),
        "API-2": ({"json_schema": {**ITEM_SCHEMA, "required": ["items", "cursor"]}}, "cursor"),
        "API-3": ({"json_schema": {**ITEM_SCHEMA, "properties": {"total": {"type": "string"}}}}, "total"),
        "API-4": ({"required_json_keys": ["items", "missing_key"]}, "missing_key"),
        "API-5": ({"expected_json": {"items": [{"id": 2}]}}, "items"),
        "API-6": ({"expected_headers": {"X-Page": "3"}}, "X-Page"),
        "API-7": ({"expected_headers": {"X-Absent": "*"}}, "X-Absent"),
        "API-8": ({"expected_content_type": "text/html"}, "text/html"),
        "API-9": ({"body_contains": ["nowhere"]}, "nowhere"),
    }
    cases = [api(i, get, expected_status_codes=[200], assertions=[a]) for i, (a, _) in checks.items()]
    job, results = run(db, env, site, "api_testing", *cases)
    for case_id, (_, word) in checks.items():
        result = results[case_id]
        assert result.status == ("passed" if word is None else "failed"), (case_id, result.error)
        assert word is None or (word in result.error and result.bug)
    assert job == ("completed", "completed", 9, 1, 8, 0)


def test_failed_assertions_are_recorded_with_evidence(db, env, site):
    fc = api("API-1", call(1, "GET", "/api/fail"), expected_status_codes=[200],
             assertions=[{"required_json_keys": ["items", "total"], "expected_content_type": "application/json"}])
    job, results = run(db, env, site, "api_testing", fc, ok("API-2"))
    failed = results["API-1"]
    row = row_of(failed)
    assert (row.status, row.http_status_code) == ("failed", 500)
    assert "500" in row.error_description and "total" in row.error_description
    assert row.response_snapshot["error_code"] == "assertion_failed"
    assert [(a["check"], a["status"]) for a in failed.steps[0]["assertions"]] == [
        ("expected_status_codes", "failed"), ("expected_content_type", "passed"), ("required_json_keys", "failed"),
    ]
    assert results["API-2"].status == "passed" and not results["API-2"].bug
    assert job == ("completed", "completed", 2, 1, 1, 0)


@pytest.mark.parametrize(
    ("expected", "words"),
    [
        ({}, ["assertion"]),
        ({"assertions": [{"max_response_time_ms": 5000}]}, ["assertion"]),
        ({"assertions": [{"json_schema": {}}]}, ["assertion"]),
        ({"assertions": [{"looks": "nice"}]}, ["looks"]),
        ({"assertions": [{"json_schema": {"type": "no-such-type"}}]}, ["schema"]),
        ({"assertions": [{"json_schema": {"$ref": "http://127.0.0.1:9/schema.json"}}]}, ["$ref"]),
        ({"expected_url_pattern": "/dashboard", "expected_status_codes": [200]}, ["URL"]),
    ],
    ids=["none", "only-timing", "empty-schema", "unknown", "invalid-schema", "remote-schema", "browser-only"],
)
def test_missing_or_unusable_assertions_cannot_pass(db, env, site, expected, words):
    job, results = run(
        db, env, site, "api_testing", api("API-1", call(1, "GET", "/api/items"), **expected), ok(), review=False
    )
    assert_inconclusive(results["API-1"], *words)
    assert results["API-9"].status == "passed"
    assert job == ("completed", "completed", 2, 1, 0, 1)


# --- Incomplete and malformed requests -------------------------------------------------------


@pytest.mark.parametrize(
    ("bad", "words"),
    [
        (call(1, "GET", None), ["endpoint"]),
        (call(1, "GET", "   "), ["endpoint"]),
        (call(1, "GET", "?page=1"), ["endpoint"]),
        (call(1, None, "/api/items"), ["method"]),
        (call(1, "GET", "/api/items", action="click_everything"), ["Unsupported action", "click_everything"]),
        (call(1, "GET", "/api/items/{item_id}"), ["item_id"]),
        (call(1, "GET", "/api/items", input_data={"path_params": {"item_id": 1}}), ["item_id"]),
        (call(1, "GET", "/api/items/{item_id}", input_data={"path_params": {"item_id": ".."}}), ["'..'"]),
        (call(1, "POST", "/api/items", input_data={"name": "Ada"}), ["name"]),
        (call(1, "GET", "/api/../admin"), ["'..'"]),
        (call(1, "GET", "//example.com/api/items"), ["//"]),
        (call(1, "GET", "GET /api/items"), ["endpoint"]),
        (call(1, "GET", "/api/items", input_data={"headers": {"X-Api-Key": "[REDACTED]"}}), ["redacted"]),
        (call(1, "GET", "/api/items", input_data={"query_params": {"user": "{{userId}}"}}), ["userId"]),
        (call(1, "POST", "/api/items", input_data={"body": {"a": 1}, "content_type": "multipart/form-data"}),
         ["multipart/form-data"]),
    ],
    ids=[
        "no-path", "blank-path", "query-only", "no-method", "unsupported-action", "unfilled-param", "unused-param",
        "dot-param", "unknown-input", "dot-segments", "protocol-relative", "method-in-path", "redacted",
        "unresolved-variable", "multipart",
    ],
)
def test_incomplete_or_malformed_request_is_not_sent_and_cannot_pass(db, env, site, bad, words):
    job, results = run(
        db, env, site, "api_testing", api("API-1", bad, expected_status_codes=[200]), ok(), review=False
    )
    assert_inconclusive(results["API-1"], *words)
    assert results["API-9"].status == "passed"
    assert sent(site) == [("GET", "/api/items")], "only the valid case may reach the server"
    assert job == ("completed", "completed", 2, 1, 0, 1)


def test_unsupported_method_in_a_saved_row_cannot_pass_or_stop_later_cases(db, env, site):
    bad, good = scenario("BE-001", "api_testing"), scenario("BE-002", "api_testing")
    codes = {"expected_status_codes": [200]}
    ids = [
        add_case(db, env, bad, request={"method": "TRACE", "path": "/api/items"}, assertions=codes),
        add_case(db, env, good, request={"method": "GET", "path": "/api/items"}, assertions=codes),
    ]
    job, results = run_saved(db, env, "api_testing", [bad, good], [ref(i) for i in ids])
    assert_inconclusive(results["BE-001"], "TRACE")
    assert results["BE-002"].status == "passed"
    assert sent(site) == [("GET", "/api/items")]


def test_incomplete_scenario_is_refused_at_review(db, env, site):
    (entry,) = save(db, env, site, "api_testing", api("API-1", call(1, "GET", "/api/items")), review=False)
    row = db.get(TestCase, entry["test_case_db_id"])
    with pytest.raises((TestValidationError, ValueError)):
        TestReviewService(db).approve_test_case(row)


# --- Ordered steps and dependencies ----------------------------------------------------------


def test_ordered_steps_run_in_order_and_share_the_session(db, env, site):
    fc = api(
        "API-1",
        call(1, "POST", "/api/login", input_data={
            "body": {"username": "{{AUTH_USERNAME}}", "password": "{{AUTH_PASSWORD}}"}},
            assertions=[{"expected_status_codes": [200]}]),
        call(2, "GET", "/api/me", input_data={"headers": {"Authorization": ""}}),
        expected_status_codes=[200], assertions=[{"expected_json": {"name": USERNAME}}],
    )
    profile_id = add_profile(db, env, "basic", username=USERNAME, password=PASSWORD)
    _, results = run(db, env, site, "api_testing", fc, auth_profile_id=profile_id)
    assert results["API-1"].status == "passed", results["API-1"].error
    assert sent(site) == [("POST", "/api/login"), ("GET", "/api/me")]
    assert [(s["source"], s["method"], s["status"]) for s in results["API-1"].steps] == [
        ("step 1", "POST", "passed"), ("step 2", "GET", "passed"),
    ]


def test_a_failed_step_stops_its_own_scenario_only(db, env, site):
    fc = api(
        "API-1",
        call(1, "GET", "/does-not-exist", assertions=[{"expected_status_codes": [200]}]),
        call(2, "GET", "/api/items"),
        expected_status_codes=[200],
    )
    job, results = run(db, env, site, "api_testing", fc, ok())
    assert results["API-1"].status == "failed" and "step 1" in results["API-1"].error
    assert [s["status"] for s in results["API-1"].steps] == ["failed", "not_run"]
    assert sent(site) == [("GET", "/does-not-exist"), ("GET", "/api/items")]
    assert job == ("completed", "completed", 2, 1, 1, 0)


def test_case_that_depends_on_a_failed_case_is_inconclusive(db, env, site):
    first = api("API-1", call(1, "GET", "/does-not-exist"), expected_status_codes=[200])
    second = ok("API-2", deps=[TestDependency(target_id="API-1")])
    third = ok("API-3", deps=[TestDependency(target_id="API-2", required_outcome="COMPLETED")])
    _, results = run(db, env, site, "api_testing", first, second, third)
    assert results["API-1"].status == "failed"
    assert_inconclusive(results["API-2"], "API-1")
    assert_inconclusive(results["API-3"], "API-2")
    assert sent(site) == [("GET", "/does-not-exist")]


# --- Association, security and target policy -------------------------------------------------


def test_evidence_belongs_to_its_own_case(db, env, site):
    cases = [
        api(f"API-{i}", call(1, "GET", f"/api/items/{i}"), expected_status_codes=[404 if i == 2 else 200])
        for i in (3, 1, 2)
    ]
    _, results = run(db, env, site, "api_testing", *cases)
    for i in (1, 2, 3):
        row = row_of(results[f"API-{i}"])
        assert row.redacted_request["url"] == f"{site.base}/api/items/{i}"
        assert row.test_case_id == results[f"API-{i}"].case_id
        assert row.response_snapshot["scenario"] == {
            "scenario_id": f"API-{i}", "capability_id": "api_testing", "plan_id": PLAN_ID,
        }
        assert row.status == ("failed" if i == 2 else "passed")


def test_saved_security_api_scenario_checks_its_own_endpoint(db, env, site):
    sec = dict(capability_id="security_testing")
    _, results = run(
        db, env, site, "security_testing",
        api("SEC-1", call(1, "GET", "/admin"), expected_status_codes=[401, 403], **sec),
        api("SEC-2", call(1, "GET", "/api/items"), expected_status_codes=[401, 403], **sec),
        api("SEC-3", call(1, "GET", "/admin"), **sec),
        review=False,
    )
    assert sent(site) == [("GET", "/admin"), ("GET", "/api/items")]
    assert results["SEC-1"].status == "passed", results["SEC-1"].error
    assert results["SEC-2"].status == "failed"
    assert_inconclusive(results["SEC-3"], "assertion")


def test_redirect_is_not_followed_to_the_homepage(db, env, site):
    _, results = run(
        db, env, site, "api_testing", api("API-1", call(1, "GET", "/moved"), expected_status_codes=[200])
    )
    assert results["API-1"].status == "failed" and "302" in results["API-1"].error
    assert sent(site) == [("GET", "/moved")]


def test_target_protection_still_applies_to_every_endpoint(db, env, site):
    """Another host, or another port on an allowed host, is never contacted."""
    port = site.server_address[1]
    job, results = run(
        db, env, site, "api_testing",
        api("API-1", call(1, "GET", "http://169.254.169.254/latest/meta-data"), expected_status_codes=[200]),
        api("API-2", call(1, "GET", f"http://127.0.0.1:{port + 1}/api/items"), expected_status_codes=[200]),
        api("API-3", call(1, "GET", f"{site.base}/api/items"), expected_status_codes=[200]),
    )
    assert_inconclusive(results["API-1"], "base URL")
    assert_inconclusive(results["API-2"], "base URL")
    assert results["API-3"].status == "passed", "an absolute URL on the project's own API is fine"
    assert sent(site) == [("GET", "/api/items")]


def test_local_targets_stay_blocked_without_permission(db, env, site):
    """Same saved row, run directly with allow_local=False."""
    (entry,) = save(db, env, site, "api_testing", ok("API-1"))
    test_run = TestRun(project_id=env.project_id, module_type="backend", status="queued", total_tests=1,
                       created_by=env.owner_id)
    db.add(test_run)
    db.commit()
    execute_backend_run_sync(test_run.id, [entry["test_case_db_id"]], allow_local=False)
    with SessionLocal() as fresh:
        (result,) = fresh.get(TestRun, test_run.id).results
        assert result.status == "error" and "restricted IP" in result.error_description
    assert site.received == []


def test_unverified_target_is_still_refused(db, env, site):
    case_ = ok("API-1")
    raw = save(db, env, site, "api_testing", case_)
    with pytest.raises(ExecutionPolicyError):
        run_saved(db, env, "api_testing", [case_], raw, require_verified_target=True)
    assert site.received == []


# --- Compatibility ---------------------------------------------------------------------------


def test_legacy_generated_rows_still_run_in_both_paths(db, env, site):
    """TestGeneratorService rows: `request`/`assertions` only, with no capability or plan label."""
    fc = scenario("BE-001", "api_testing")
    row_id = add_case(
        db, env, fc, capability_id=None, plan_id=None, functional_case_id=None,
        request={"method": "GET", "path": "/api/items", "query_params": {"page": 2}, "headers": {"X-Old": "1"}},
        assertions={"expected_status_codes": [200], "max_response_time_ms": 5000, "required_json_keys": ["items"],
                    "expected_content_type": "application/json"},
    )
    _, results = run_saved(db, env, "api_testing", [fc], [ref(row_id)])
    assert results["BE-001"].status == "passed", results["BE-001"].error

    test_run = TestRun(project_id=env.project_id, module_type="backend", status="queued", total_tests=1,
                       created_by=env.owner_id)
    db.add(test_run)
    db.commit()
    execute_backend_run_sync(test_run.id, [row_id], allow_local=True)
    with SessionLocal() as fresh:
        assert [r.status for r in fresh.get(TestRun, test_run.id).results] == ["passed"]
    assert sent(site) == [("GET", "/api/items?page=2")] * 2


def test_row_saved_before_the_fix_runs_its_own_request(db, env, site):
    """Old rows hold the endpoint only in their steps. They are read, not rewritten."""
    fc = api("API-1", call(1, "PUT", "/api/items/5", input_data={"body": {"n": 1}}), expected_status_codes=[200])
    steps = [s.model_dump(mode="json", exclude_none=True) for s in fc.steps]
    row_id = add_case(db, env, fc, steps=steps, start_url=f"{site.base}/", functional_scenario=fc.model_dump(mode="json"))
    before = definition_of(row_id)
    _, results = run_saved(db, env, "api_testing", [fc], [ref(row_id)])
    assert results["API-1"].status == "passed", results["API-1"].error
    assert sent(site) == [("PUT", "/api/items/5")] and json.loads(site.received[0]["body"]) == {"n": 1}
    assert definition_of(row_id) == before


def test_generated_api_case_saved_through_the_bridge_keeps_every_field(db, env, site):
    """Generator output, including its original `request`, must survive conversion and storage."""
    generated = {
        "test_case_id": "BE-001", "title": "Items for a token", "description": "List the items of one owner",
        "category": "functional",
        "request": {
            "method": "POST", "path": "/api/items/{id}", "path_params": {"id": 3}, "query_params": {"page": 1},
            "headers": {"Authorization": "{{AUTH_HEADER}}"}, "body": {"token": "{{AUTH_BEARER_TOKEN}}", "name": "Ada"},
        },
        "assertions": {"expected_status_codes": [200], "json_schema": {
            "type": "object", "properties": {"token": {"type": "string"}}, "required": ["items"]}},
        "expected_result": "The items are returned",
    }
    fc = functional_case_from_backend(generated, capability_id="api_testing")
    profile_id = add_profile(db, env, "bearer", token=TOKEN)
    plan = UnifiedTestPlan(
        plan_id=PLAN_ID, project_id=env.project_id, target_url=f"{site.base}/",
        capability_items=[item("api_testing", [fc], [generated])],
    )
    saved, _ = FunctionalTestCasePersistenceBridge(db).persist_plan_cases(plan, project_id=env.project_id)
    (entry,) = saved.capability_items[0].raw_scenarios
    definition = definition_of(entry["test_case_db_id"])
    assert definition["request"] == generated["request"]
    assert definition["assertions"] == generated["assertions"]

    TestReviewService(db).approve_test_case(db.get(TestCase, entry["test_case_db_id"]))
    _, results = run_saved(db, env, "api_testing", [fc], [entry], auth_profile_id=profile_id)
    assert results["BE-001"].status == "passed", results["BE-001"].error
    assert sent(site) == [("POST", "/api/items/3?page=1")]
    assert json.loads(site.received[0]["body"]) == {"token": TOKEN, "name": "Ada"}
    assert TOKEN not in str(definition) + str(row_of(results["BE-001"]).redacted_request)


def test_reviewer_edit_is_what_runs(db, env, site):
    fc = ok("API-1")
    raw = save(db, env, site, "api_testing", fc)
    row = db.get(TestCase, raw[0]["test_case_db_id"])
    edited = {**row.structured_definition, "request": {**row.structured_definition["request"], "path": "/api/items/77"}}
    review = TestReviewService(db)
    review.update_test_case(row, TestCaseUpdate(structured_definition=edited))
    review.approve_test_case(row)
    _, results = run_saved(db, env, "api_testing", [fc], raw)
    assert results["API-1"].status == "passed", results["API-1"].error
    assert sent(site) == [("GET", "/api/items/77")]
