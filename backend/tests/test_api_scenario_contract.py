"""In-memory tests for the saved API scenario contract: no database and no HTTP."""

import json
from types import SimpleNamespace

import pytest

from app.automation.api_scenario import (
    ApiCall,
    ApiScenarioError,
    check_response,
    compile_api_scenario,
    prepare_request,
)
from app.automation.auth_manager import AuthManager
from app.security.credential_vault import build_ai_safe_auth_summary, encrypt_credentials
from app.security.redaction import redact_request_definition
from app.services.test_review import _validate_structured_definition
from app.testing_library import ExpectedResult, FunctionalTestCase, TestStep, functional_case_from_backend
from app.testing_library.orchestrator import _redact_raw_scenarios

BASE = ["http://api.test/v1", "http://www.test"]
OK = {"expected_status_codes": [200]}


def build(request: dict, secrets: dict | None = None, **kwargs):
    scenario = compile_api_scenario({"request": request, "assertions": OK}, available_secrets=secrets or {})
    return prepare_request(scenario.calls[0], BASE, secrets or {}, **kwargs)


def failures(assertions: dict, body: object = None, *, status=200, headers=None, text: str | None = None) -> list[str]:
    results = check_response(
        assertions, status=status, headers=headers or {}, elapsed_ms=5,
        body=json.dumps(body) if text is None else text,
    )
    assert len(results) >= 1
    return [r["message"] for r in results if r["status"] == "failed"]


def functional(*steps: dict, **expected) -> FunctionalTestCase:
    return FunctionalTestCase(
        test_case_id="API-1", module="core", feature="api", title="API case", description="API case",
        execution_scope="backend",
        steps=[
            TestStep(**{"step_number": i, "action": "api_request", "scope": "backend", "description": "Call it",
                        "expected_outcome": "Works", **s})
            for i, s in enumerate(steps, start=1)
        ],
        expected_results=[ExpectedResult(summary="Works", **expected)],
    )


# --- Requests --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "url"),
    [
        ("/", "http://api.test/v1/"),
        ("/api/login", "http://api.test/v1/api/login"),
        ("api/login", "http://api.test/v1/api/login"),
        ("/search?q=a&b=", "http://api.test/v1/search?q=a&b="),
        ("http://www.test/api/x", "http://www.test/api/x"),
        ("http://api.test:80/x", "http://api.test:80/x"),
    ],
)
def test_endpoint_resolution(path, url):
    assert build({"method": "get", "path": path}).url == url


@pytest.mark.parametrize(
    "path",
    ["", "  ", "?a=1", "//evil.test/x", "http://evil.test/x", "https://api.test/x", "http://api.test@evil.test/x",
     "file:///etc/passwd", "/a/../b", "/a/%2e%2e/b", "/a\\b", "/a#b", "GET /a", "http://api.test:x/a", None],
)
def test_endpoint_that_cannot_be_requested_as_written_is_refused(path):
    with pytest.raises(ApiScenarioError):
        build({"method": "GET", "path": path})


def test_root_is_only_requested_when_it_was_saved():
    for definition in ({}, {"request": {}}, {"request": None, "steps": []}, {"assertions": OK}):
        with pytest.raises(ApiScenarioError, match="no API request"):
            compile_api_scenario(definition)
    assert build({"method": "GET", "path": "/"}).url.endswith("/v1/")


@pytest.mark.parametrize("method", [None, "", "TRACE", "CONNECT", "FETCH"])
def test_missing_or_unsupported_method_is_refused(method):
    with pytest.raises(ApiScenarioError, match="method"):
        build({"method": method, "path": "/x"})


@pytest.mark.parametrize(
    "request_fields",
    [
        {"path": "/u/{id}"},
        {"path": "/u/:id"},
        {"path": "/u/{id}", "path_params": {"id": ""}},
        {"path": "/u/{id}", "path_params": {"id": None}},
        {"path": "/u/{id}", "path_params": {"id": [1, 2]}},
        {"path": "/u", "path_params": {"id": 1}},
        {"path": "/u", "query_params": {"a": None}},
        {"path": "/u", "query_params": {"a": {"b": 1}}},
        {"path": "/u", "timeout": 5},
        {"path": "/u", "headers": {"X": 5}},
        {"path": "/u", "headers": {"Content-Type": "text/plain"}, "content_type": "application/json", "body": "x"},
        {"path": "/u", "body": {"a": 1}, "content_type": "text/plain"},
        {"path": "/u", "body": {"password": "[REDACTED]"}},
        {"path": "/u?token=%5BREDACTED%5D"},
        {"path": "/u", "headers": {"X": "{{SOMETHING}}"}},
        {"path": "/u", "body": "{{ baseUrl }}"},
    ],
)
def test_incomplete_request_is_refused(request_fields):
    with pytest.raises(ApiScenarioError):
        build({"method": "POST", **request_fields})


def test_request_fields_are_sent_exactly():
    request = build(
        {"method": "PUT", "path": "/u/:id/{part}", "path_params": {"id": "a/b", "part": "{{AUTH_USERNAME}}"},
         "query_params": {"on": False, "tag": ["x", "y"]}, "headers": {"X-Key": "k-{{AUTH_PASSWORD}}"},
         "body": {"user": "{{AUTH_USERNAME}}", "n": None, "probe": "{{7*7}}"}},
        {"AUTH_USERNAME": "q a", "AUTH_PASSWORD": "pw"},
        auth_params={"key": "p", "on": "replaced"},
    )
    assert request.url == "http://api.test/v1/u/a%2Fb/q%20a?key=p&on=false&tag=x&tag=y"
    assert request.headers == {"X-Key": "k-pw", "Content-Type": "application/json"}
    assert json.loads(request.data) == {"user": "q a", "n": None, "probe": "{{7*7}}"}
    assert build({"method": "POST", "path": "/u", "body": {}}).data == b"{}"
    assert build({"method": "POST", "path": "/u"}).data is None


@pytest.mark.parametrize(
    ("auth_type", "credentials"),
    [
        ("bearer", {"token": "tok"}),
        ("basic", {"username": "u", "password": "p"}),
        ("api_key", {"key_name": "X-Key", "api_key": "k"}),
        ("cookie", {"cookies": {"sid": "1"}}),
    ],
)
def test_auth_profiles_provide_the_references_that_prompts_offer(auth_type, credentials):
    profile = SimpleNamespace(
        module_type="backend", auth_type=auth_type, encrypted_credentials=encrypt_credentials(credentials)
    )
    bundle = AuthManager().build_backend_auth_bundle(profile, SimpleNamespace(allowed_domains=[]))
    offered = {r.strip("{}") for r in build_ai_safe_auth_summary("backend", auth_type)["secret_references"]}
    assert offered <= bundle.secrets.keys()
    assert bundle.secrets.get("AUTH_HEADER") == bundle.headers.get("Authorization")
    assert not any(str(v) in repr(bundle).split("cookies=")[-1] for v in bundle.secrets.values() if len(v) > 2)


# --- Assertions ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "assertions",
    [None, {}, {"max_response_time_ms": 100}, {"expected_status_codes": []}, {"json_schema": {}},
     {"required_json_keys": [], "expected_headers": {}}],
)
def test_nothing_to_check_is_not_verification(assertions):
    scenario = compile_api_scenario({"request": {"method": "GET", "path": "/x"}, "assertions": assertions})
    assert not scenario.verifies


@pytest.mark.parametrize(
    "assertions",
    [{"status": 200}, {"expected_status_codes": ["ok"]}, {"json_schema": {"type": "nope"}}, ["status is 200"],
     {"json_schema": {"properties": {"a": {"$ref": "file:///etc/passwd"}}}}, {"expected_headers": {"X": 1}}],
)
def test_unusable_assertions_are_refused(assertions):
    with pytest.raises(ApiScenarioError):
        compile_api_scenario({"request": {"method": "GET", "path": "/x"}, "assertions": assertions})


def test_response_checks():
    body = {"id": 1, "active": True, "tags": [{"n": "a"}], "extra": None}
    assert failures({"expected_json": {"id": 1, "tags": [{"n": "a"}], "extra": None}}, body) == []
    assert "$.active" in failures({"expected_json": {"active": 1}}, body)[0], "true is not 1"
    assert "$.tags" in failures({"expected_json": {"tags": []}}, body)[0]
    assert "$.gone is missing" in failures({"expected_json": {"gone": None}}, body)[0]
    assert failures({"json_schema": {"type": "object"}, "required_json_keys": ["id"]}, text="<html>")[0:2]
    assert failures({"json_schema": {"type": "null"}}, None) == []
    assert failures({"expected_headers": {"cache-control": "no-*"}}, headers={"Cache-Control": "no-store"}) == []
    assert failures({"expected_headers": {"X-Page": "1"}}, headers={"X-Page": "10"})
    assert len(failures({**OK, "body_contains": ["a", "zz"], "max_response_time_ms": 1}, "a", status=404)) == 3


def test_failure_messages_do_not_quote_secrets():
    body, headers = {"token": "abc-secret", "nested": {"api_key": "xyz-secret"}}, {"Set-Cookie": "sid=qq-secret"}
    text = " ".join(
        failures({"json_schema": {"properties": {"token": {"type": "integer"}}}}, body)
        + failures({"json_schema": {"type": "array"}}, body)
        + failures({"expected_json": {"nested": {"api_key": "other"}}}, body)
        + failures({"expected_headers": {"Set-Cookie": "x"}}, body, headers=headers)
    )
    assert "secret" not in text and "$.token" in text and "$.nested.api_key" in text


# --- Functional scenarios --------------------------------------------------------------------


def test_one_step_is_stored_in_the_canonical_form():
    definition = functional(
        {"target": "/a", "endpoint_method": "POST", "input_data": {"body": {"x": None}, "headers": {}},
         "assertions": [{"required_json_keys": ["a"]}]},
        expected_status_codes=[201], assertions=[{"required_json_keys": ["b"]}, OK | {"expected_status_codes": [201]}],
    ).to_structured_definition()
    assert definition["request"] == {"method": "POST", "path": "/a", "body": {"x": None}}
    assert definition["assertions"] == {"required_json_keys": ["a", "b"], "expected_status_codes": [201]}


def test_several_steps_stay_ordered_and_can_be_reviewed():
    case = functional(
        {"target": "/a", "endpoint_method": "POST"}, {"target": "/b", "endpoint_method": "GET"},
        expected_status_codes=[200],
    )
    definition = case.to_structured_definition()
    assert "request" not in definition
    scenario = compile_api_scenario(definition)
    assert [(c.source, c.request["path"], c.assertions) for c in scenario.calls] == [
        ("step 1", "/a", {}), ("step 2", "/b", OK),
    ]
    _validate_structured_definition("backend", definition)
    unchecked = functional({"target": "/a", "endpoint_method": "GET"}, {"target": "/b", "endpoint_method": "GET"})
    for bad in (unchecked, functional({"target": "/a"}, **OK)):
        with pytest.raises(ValueError):  # TestValidationError, or the request schema's own error
            _validate_structured_definition("backend", bad.to_structured_definition())


def test_conflicting_expectations_are_refused():
    step = {"target": "/a", "endpoint_method": "GET", "assertions": [OK]}
    definition = functional(step, expected_status_codes=[404]).to_structured_definition()
    assert "request" not in definition
    with pytest.raises(ApiScenarioError, match="also expects"):
        compile_api_scenario(definition)


def test_conversion_never_invents_an_endpoint_method_or_status():
    case = functional_case_from_backend({"test_case_id": "BE-001", "title": "No request", "request": {}})
    assert (case.steps[0].target, case.steps[0].endpoint_method) == (None, None)
    with pytest.raises(ApiScenarioError):
        compile_api_scenario(case.to_structured_definition())
    legacy = FunctionalTestCase.from_structured_definition({"request": {"method": "GET", "path": "/x"}})
    assert legacy.expected_results[0].expected_status_codes == []


# --- Redaction -------------------------------------------------------------------------------


def test_saved_requests_keep_references_and_lose_secrets():
    request = {
        "method": "POST", "path": "/x?token={{AUTH_BEARER_TOKEN}}&api_key=raw1&page=2",
        "headers": {"Authorization": "Bearer {{AUTH_BEARER_TOKEN}}", "X-Api-Key": "vault:prod.key", "Cookie": "sid=raw2"},
        "body": {"password": "raw3", "secret": {"nested": "raw4", "ref": "{{AUTH_PASSWORD}}"}, "token": "", "session": None},
    }
    (saved,) = _redact_raw_scenarios([{"title": "t", "request": request}])
    assert saved["request"] == {
        "method": "POST", "path": "/x?token={{AUTH_BEARER_TOKEN}}&api_key=[REDACTED]&page=2",
        "headers": {"Authorization": "Bearer {{AUTH_BEARER_TOKEN}}", "X-Api-Key": "vault:prod.key", "Cookie": "[REDACTED]"},
        "body": {"password": "[REDACTED]", "secret": {"nested": "[REDACTED]", "ref": "{{AUTH_PASSWORD}}"}, "token": "", "session": None},
    }
    assert redact_request_definition("grant=x&token={{AUTH_BEARER_TOKEN}}&password=raw") == (
        "grant=x&token={{AUTH_BEARER_TOKEN}}&password=[REDACTED]"
    )


def test_saved_schema_for_a_sensitive_field_keeps_its_structure():
    schema = {"properties": {"token": {"type": "string", "minLength": 8, "const": "raw"}}, "required": ["token"]}
    saved = redact_request_definition({"json_schema": schema, "required_json_keys": ["token"]})
    assert saved["json_schema"]["properties"]["token"] == {"type": "string", "minLength": 8, "const": "[REDACTED]"}
    assert saved["required_json_keys"] == saved["json_schema"]["required"] == ["token"]


def test_prepared_request_for_evidence_holds_no_secret():
    call = ApiCall("request", {"method": "POST", "path": "/x", "body": {"u": "{{AUTH_USERNAME}}"}}, OK)
    assert b"[REDACTED]" in prepare_request(call, BASE, {"AUTH_USERNAME": "[REDACTED]"}).data
