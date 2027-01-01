import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.database.session import SessionLocal
from app.models.discovery import DiscoveredEndpoint, DiscoveredPage
from app.models.execution import TestRun
from app.models.test_case import TestCase
from app.services.test_generator import GeminiClient
from app.services.test_validator import (
    TestValidationError,
    validate_backend_generation,
    validate_frontend_generation,
)
from app.workers import jobs_worker


def _sample_page() -> DiscoveredPage:
    return DiscoveredPage(
        project_id=1,
        url="https://app.example.com/login",
        route_path="/login",
        title="Login",
        requires_auth=True,
        http_status=200,
        interactive_elements={"forms": [], "buttons": []},
        navigation_links=["https://app.example.com/login"],
    )


def _sample_endpoint() -> DiscoveredEndpoint:
    return DiscoveredEndpoint(
        project_id=1,
        source="openapi",
        method="GET",
        path="/users",
        full_url="https://api.example.com/users",
        summary="List users",
        auth_required=True,
        is_destructive=False,
    )


def test_generated_cases_that_cannot_run_are_discarded(caplog) -> None:
    def case(case_id: str, title_check: dict) -> dict:
        return {
            "test_case_id": case_id,
            "title": "Login page title",
            "description": "Checks the page title",
            "category": "navigation",
            "priority": "P1",
            "severity": "medium",
            "target_route": "/login",
            "steps": [{"action": "navigate", "url": "/login"}, {"action": "assert_title", **title_check}],
            "expected_result": "Title is shown",
        }

    broken, good = case("FE-001", {}), case("FE-002", {"expected_text": "Login"})
    kept = validate_frontend_generation({"test_cases": [broken, good]}, [_sample_page()])
    assert [c.test_case_id for c in kept] == ["FE-002"]
    assert "FE-001" in caplog.text and "no expected text" in caplog.text
    with pytest.raises(TestValidationError, match="FE-001.*no expected text"):
        validate_frontend_generation({"test_cases": [broken]}, [_sample_page()])


def test_a_test_that_cannot_fail_is_left_out(caplog) -> None:
    def case(case_id: str, title: str, *checks: dict) -> dict:
        return {
            "test_case_id": case_id, "title": title, "description": "Submits the form", "category": "authentication", "priority": "P1",
            "severity": "high", "target_route": "/login", "expected_result": "The form is sent",
            "steps": [
                {"action": "navigate", "url": "/login"}, {"action": "fill", "selector": "#email", "value": "a@example.com"},
                {"action": "click", "selector": "button[type=submit]"}, *checks,
            ],
        }

    stays = {"action": "assert_url", "url": "/login"}
    weak = case("FE-001", "Send the form with a valid email", stays)
    others = [
        case("FE-002", "Send the form with an unknown email", stays),
        case("FE-003", "Send the form", stays, {"action": "assert_text", "selector": "body", "expected_text": "Sent"}),
    ]
    kept = validate_frontend_generation({"test_cases": [weak, *others]}, [_sample_page()])
    assert [c.test_case_id for c in kept] == ["FE-002", "FE-003"] and "FE-001: its only check is true before" in caplog.text
    assert len(validate_frontend_generation({"test_cases": [weak]}, [_sample_page()])) == 1  # better than none


def test_validator_rejects_code_injection_and_unsupported_actions() -> None:
    malicious_frontend = {
        "test_cases": [
            {
                "test_case_id": "FE-001",
                "title": "Injected script",
                "description": "Attempts script injection",
                "category": "security",
                "priority": "P0",
                "severity": "critical",
                "target_route": "/login",
                "preconditions": [],
                "steps": [{"action": "fill", "selector": "#email", "value": "<script>alert(1)</script>"}],
                "expected_result": "Rejected",
            }
        ]
    }
    with pytest.raises(TestValidationError):
        validate_frontend_generation(malicious_frontend, [_sample_page()])

    unsupported_action = {
        "test_cases": [
            {
                "test_case_id": "FE-002",
                "title": "Bad action",
                "description": "Unsupported action name",
                "category": "auth",
                "priority": "P1",
                "severity": "medium",
                "target_route": "/login",
                "preconditions": [],
                "steps": [{"action": "execute_python", "value": "print(1)"}],
                "expected_result": "Rejected",
            }
        ]
    }
    with pytest.raises(TestValidationError):
        validate_frontend_generation(unsupported_action, [_sample_page()])


def test_validator_rejects_invented_routes_and_endpoints() -> None:
    invented_route = {
        "test_cases": [
            {
                "test_case_id": "FE-003",
                "title": "Invented route",
                "description": "References non-existent route",
                "category": "navigation",
                "priority": "P1",
                "severity": "medium",
                "target_route": "/secret-admin-panel",
                "preconditions": [],
                "steps": [{"action": "navigate", "url": "/secret-admin-panel"}],
                "expected_result": "Loads",
            }
        ]
    }
    with pytest.raises(TestValidationError):
        validate_frontend_generation(invented_route, [_sample_page()])

    invented_endpoint = {
        "test_cases": [
            {
                "test_case_id": "BE-001",
                "title": "Invented endpoint",
                "description": "Calls undiscovered endpoint",
                "category": "api",
                "priority": "P0",
                "severity": "high",
                "preconditions": [],
                "request": {"method": "DELETE", "path": "/users/1"},
                "assertions": {"expected_status_codes": [204]},
                "expected_result": "User deleted",
            }
        ]
    }
    with pytest.raises(TestValidationError):
        validate_backend_generation(invented_endpoint, [_sample_endpoint()])


def test_ai_generation_end_to_end_persists_approved_tests_without_secrets_or_execution(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ALLOW_LOCAL_TARGETS", True)

    proj_resp = client.post(
        "/api/v1/projects",
        json={
            "name": "AI Gen Project",
            "base_url": "https://app.example.com",
            "api_base_url": "https://api.example.com",
            "allowed_domains": ["app.example.com", "api.example.com"],
        },
    )
    assert proj_resp.status_code == 201
    project_id = proj_resp.json()["id"]

    captured_prompts: list[str] = []

    def fake_generate_json(self, system_prompt: str, user_prompt: str) -> str:
        captured_prompts.append(system_prompt + "\n" + user_prompt)
        if "discovered_pages" in user_prompt:
            return json.dumps(
                {
                    "test_cases": [
                        {
                            "test_case_id": "FE-001",
                            "title": "Valid user login",
                            "description": "Verify login form accepts credentials",
                            "category": "authentication",
                            "priority": "P0",
                            "severity": "critical",
                            "target_route": "/login",
                            "preconditions": ["User account exists"],
                            "steps": [
                                {"action": "fill", "selector": "input[name='email']", "value": "{{AUTH_USERNAME}}"},
                                {"action": "fill", "selector": "input[name='password']", "value": "{{AUTH_PASSWORD}}"},
                                {"action": "click", "selector": "button[type='submit']"},
                            ],
                            "expected_result": "User is authenticated",
                        }
                    ]
                }
            )
        return json.dumps(
            {
                "test_cases": [
                    {
                        "test_case_id": "BE-001",
                        "title": "List users returns 200",
                        "description": "Verify GET /users returns user list",
                        "category": "functional",
                        "priority": "P0",
                        "severity": "high",
                        "is_destructive": False,
                        "preconditions": ["Authenticated bearer token"],
                        "request": {"method": "GET", "path": "/users"},
                        "assertions": {"expected_status_codes": [200], "max_response_time_ms": 2000},
                        "expected_result": "HTTP 200 with JSON response",
                    }
                ]
            }
        )

    monkeypatch.setattr(GeminiClient, "generate_json", fake_generate_json)

    try:
        # Store secret credential in auth profile
        client.post(
            f"/api/v1/projects/{project_id}/auth-profiles/frontend",
            json={
                "name": "FE Auth",
                "login_url": "https://app.example.com/login",
                "credentials": {
                    "username": "qa@example.com",
                    "password": "RealSecretPassword99!",
                },
            },
        )

        # Seed discovered page and endpoint in MySQL
        db = SessionLocal()
        try:
            db.add(
                DiscoveredPage(
                    project_id=project_id,
                    url="https://app.example.com/login",
                    route_path="/login",
                    title="Login",
                    requires_auth=True,
                    http_status=200,
                    interactive_elements={"forms": [{"fields": [{"name": "email"}, {"name": "password"}]}]},
                    navigation_links=["https://app.example.com/login"],
                )
            )
            db.add(
                DiscoveredEndpoint(
                    project_id=project_id,
                    source="openapi",
                    method="GET",
                    path="/users",
                    full_url="https://api.example.com/users",
                    summary="List users",
                    auth_required=True,
                    is_destructive=False,
                )
            )
            db.commit()
        finally:
            db.close()

        monkeypatch.setattr(
            "app.api.jobs.generate_frontend_tests_job_task.delay",
            lambda job_id: SimpleNamespace(id=f"gen-fe-{job_id}"),
        )
        monkeypatch.setattr(
            "app.api.jobs.generate_backend_tests_job_task.delay",
            lambda job_id: SimpleNamespace(id=f"gen-be-{job_id}"),
        )

        fe_gen = client.post(
            f"/api/v1/projects/{project_id}/frontend/generate-tests",
            json={"max_cases": 5},
        )
        assert fe_gen.status_code == 202
        assert fe_gen.headers.get("Deprecation") == "true"
        fe_job_id = fe_gen.json()["id"]
        jobs_worker.execute_generate_frontend_job_sync(fe_job_id)

        fe_res = client.get(f"/api/v1/jobs/{fe_job_id}/result")
        assert fe_res.status_code == 200
        assert fe_res.json()["job"]["result_reference"]["generated_count"] == 1
        fe_case = fe_res.json()["data"]["test_cases"][0]
        assert fe_case["approval_status"] == "approved" and fe_case["approved_by"] is None
        assert fe_case["structured_definition"]["test_case_id"] == "FE-001"
        assert fe_case["structured_definition"]["priority"] == "P0"

        be_gen = client.post(
            f"/api/v1/projects/{project_id}/backend/generate-tests",
            json={"max_cases": 5},
        )
        assert be_gen.status_code == 202
        assert be_gen.headers.get("Deprecation") == "true"
        be_job_id = be_gen.json()["id"]
        jobs_worker.execute_generate_backend_job_sync(be_job_id)

        be_res = client.get(f"/api/v1/jobs/{be_job_id}/result")
        assert be_res.status_code == 200
        assert be_res.json()["job"]["result_reference"]["generated_count"] == 1
        be_case = be_res.json()["data"]["test_cases"][0]
        assert be_case["approval_status"] == "approved"
        assert be_case["structured_definition"]["test_case_id"] == "BE-001"

        # Confirm secrets were never sent in any AI prompt
        assert len(captured_prompts) == 2
        assert all("RealSecretPassword99!" not in p for p in captured_prompts)
        assert "{{AUTH_PASSWORD}}" in captured_prompts[0]

        # Confirm tests were stored in MySQL and NOT executed automatically
        db = SessionLocal()
        try:
            saved_count = db.query(TestCase).filter(TestCase.project_id == project_id).count()
            runs_count = db.query(TestRun).filter(TestRun.project_id == project_id).count()
            assert saved_count == 2
            assert runs_count == 0
        finally:
            db.close()
    finally:
        client.delete(f"/api/v1/projects/{project_id}")


def test_prompt_lists_the_form_fields_that_the_crawler_saved() -> None:
    """The crawler saves `fields`. When they were dropped, the AI could only click the submit button."""
    from app.services.prompt_templates import _compact_interactive_elements

    def field(name: str, **extra) -> dict:
        return {"tag": "input", "type": "text", "name": name, "id": None, "required": False, "visible": True,
                "locators": [], **extra}

    form = {
        "id": None,
        "method": "get",
        "fields": [
            field("email", id="_R_6slfivb_", type="email", required=True, label="Work email"),
            field("phone", id="phone-number"),
            field("csrf", type="hidden", visible=False),
            field("nickname", visible=False),
            field("plan", tag="select", type="select", options=[{"value": "1", "text": "Free"}]),
        ],
    }
    (compacted,) = _compact_interactive_elements({"forms": [form]})["forms"]
    by_name = {f["name"]: f for f in compacted["inputs"]}
    assert list(by_name) == ["email", "phone", "nickname", "plan"], "hidden inputs cannot be filled"
    assert by_name["email"] == {
        "selector": 'input[name="email"]', "tag": "input", "type": "email", "name": "email",
        "label": "Work email", "required": True,
    }, "a generated id is not a stable selector"
    assert by_name["phone"]["selector"] == "#phone-number"
    assert by_name["nickname"]["visible"] is False
    assert by_name["plan"]["options"] == ["Free"]

    many = {"id": "contact", "fields": [field(f"f{i}", required=i >= 18) for i in range(20)]}
    (compacted,) = _compact_interactive_elements({"forms": [many]})["forms"]
    assert len(compacted["inputs"]) == 15
    assert {"#contact input[name=\"f18\"]", "#contact input[name=\"f19\"]"} <= {f["selector"] for f in compacted["inputs"]}


def test_compact_interactive_elements_caps_and_deduplicates_buttons() -> None:
    from app.services.prompt_templates import _compact_interactive_elements

    buttons = [{"text": f"Btn {i % 30}", "selector": f"#btn-{i % 30}"} for i in range(100)]
    compacted = _compact_interactive_elements(
        {
            "meta_description": "x" * 300,
            "link_count": 50,
            "forms": [{"action": f"/f{i}", "inputs": list(range(20))} for i in range(10)],
            "standalone_inputs": [{"name": f"in{i}"} for i in range(30)],
            "buttons": buttons,
        }
    )
    assert len(compacted["meta_description"]) == 160
    assert len(compacted["forms"]) == 3
    assert len(compacted["forms"][0]["inputs"]) == 8
    assert len(compacted["standalone_inputs"]) == 20
    assert len(compacted["buttons"]) == 20


def test_frontend_generation_surfaces_gemini_429_as_429(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.test_generator import GeminiAPIError, GeminiClient

    monkeypatch.setattr(settings, "ALLOW_LOCAL_TARGETS", True)

    proj_resp = client.post(
        "/api/v1/projects",
        json={
            "name": "Gemini 429 Test",
            "base_url": "https://app.example.com",
            "allowed_domains": ["app.example.com"],
        },
    )
    assert proj_resp.status_code == 201
    project_id = proj_resp.json()["id"]

    try:
        db = SessionLocal()
        try:
            db.add(
                DiscoveredPage(
                    project_id=project_id,
                    url="https://app.example.com/login",
                    route_path="/login",
                    title="Login",
                    requires_auth=False,
                    http_status=200,
                    interactive_elements={},
                    navigation_links=[],
                )
            )
            db.commit()
        finally:
            db.close()

        def raise_429(self, system_prompt: str, user_prompt: str) -> str:
            raise GeminiAPIError(429, "Gemini API rate limit reached (HTTP 429).")

        monkeypatch.setattr(GeminiClient, "generate_json", raise_429)
        monkeypatch.setattr(
            "app.api.jobs.generate_frontend_tests_job_task.delay",
            lambda job_id: SimpleNamespace(id=f"gen-fe-{job_id}"),
        )

        resp = client.post(
            f"/api/v1/projects/{project_id}/frontend/generate-tests",
            json={"max_cases": 5},
        )
        assert resp.status_code == 202
        job_id = resp.json()["id"]
        jobs_worker.execute_generate_frontend_job_sync(job_id)

        status_resp = client.get(f"/api/v1/jobs/{job_id}")
        assert status_resp.status_code == 200
        assert status_resp.json()["status"] == "failed"
        assert "rate limit" in status_resp.json()["error_details"].lower()
    finally:
        client.delete(f"/api/v1/projects/{project_id}")


def test_parse_json_output_handles_llm_edge_cases() -> None:
    from app.services.test_validator import TestValidationError, parse_json_output

    # 1. Trailing extra data
    assert parse_json_output('{"test_cases": [{"id": 1}]}\n\nNote: extra') == {
        "test_cases": [{"id": 1}]
    }
    # 2. Leading prose + markdown fence + trailing prose + UTF-8 BOM
    fenced = '\ufeffHere is the JSON:\n```json\n{"test_cases": [{"id": 2}]}\n```\nDone!'
    assert parse_json_output(fenced) == {"test_cases": [{"id": 2}]}
    # 3. Trailing commas inside object/array without corrupting string commas
    trailing_comma = '{"test_cases": [{"title": "a, b", "steps": [1, 2,],},],}'
    assert parse_json_output(trailing_comma) == {
        "test_cases": [{"title": "a, b", "steps": [1, 2]}]
    }
    # 4. Top-level array normalized to {"test_cases": [...]}
    assert parse_json_output('[{"test_case_id": "FE-001"}]') == {
        "test_cases": [{"test_case_id": "FE-001"}]
    }
    # 5. Unescaped newline inside string literal
    assert parse_json_output('{"test_cases": [{"title": "line1\nline2"}]}') == {
        "test_cases": [{"title": "line1\nline2"}]
    }
    # 6. Truly empty / malformed / non-object JSON still raises TestValidationError
    for bad in ("", "   ", "not json at all", '{"test_cases": [}', '"just a string"'):
        with pytest.raises(TestValidationError):
            parse_json_output(bad)
