from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.security.execution_policy import ExecutionPolicyError
from app.security.target_validation import TargetValidationError
from app.testing_library import (
    CapabilityDiscoveryInput,
    CapabilityExecutionInput,
    CapabilityGenerationInput,
    CapabilityRegistry,
    TestingCapability,
)
from app.testing_library.capabilities.api_testing import (
    API_TESTING_METADATA,
    ApiTestingCapability,
    register_api_testing_capability,
)


def _sample_project(*, env: str = "staging") -> SimpleNamespace:
    return SimpleNamespace(
        id=9,
        owner_id=3,
        base_url="https://api.example.test",
        api_base_url="https://api.example.test",
        allowed_domains=["api.example.test"],
        environment_type=env,
        target_verified=True,
    )


def _sample_endpoints() -> list[SimpleNamespace]:
    return [
        SimpleNamespace(
            id=1,
            source="openapi",
            method="GET",
            path="/api/v1/users",
            full_url="https://api.example.test/api/v1/users?token=secret-q",
            summary="List users",
            auth_required=True,
            is_destructive=False,
            request_schema=None,
            response_schema={"type": "array"},
            headers_template={"Authorization": "Bearer supersecret-jwt"},
        ),
        SimpleNamespace(
            id=2,
            source="openapi",
            method="DELETE",
            path="/api/v1/users/1",
            full_url="https://api.example.test/api/v1/users/1",
            summary="Delete user",
            auth_required=True,
            is_destructive=True,
            request_schema=None,
            response_schema=None,
            headers_template=None,
        ),
    ]


def test_explicit_registration_and_metadata():
    reg = CapabilityRegistry()
    assert reg.list_all() == []

    meta = register_api_testing_capability(reg)
    assert meta == API_TESTING_METADATA
    assert meta.capability_id == "api_testing"
    assert meta.module_type == "backend"
    assert meta.rag_scope == "backend"
    assert meta.requires_approval is True
    assert meta.supports_destructive is True
    assert isinstance(reg.get("api_testing"), TestingCapability)


def test_discover_delegates_to_api_discovery_and_redacts_secrets():
    disc_svc = MagicMock()
    disc_svc.import_openapi.return_value = _sample_endpoints()
    cap = ApiTestingCapability(
        db=MagicMock(),
        discovery_service_factory=lambda db: disc_svc,
    )
    project = _sample_project()

    with pytest.raises(TargetValidationError):
        cap.discover(
            CapabilityDiscoveryInput(
                project_id=9,
                target_url="http://127.0.0.1:8000/openapi.json",
                options={"project": project, "source": "openapi"},
            )
        )

    res = cap.discover(
        CapabilityDiscoveryInput(
            project_id=9,
            target_url="https://api.example.test/openapi.json",
            options={
                "project": project,
                "source": "openapi",
                "spec_content": "{}",
                "allow_local": True,
            },
        )
    )
    disc_svc.import_openapi.assert_called_once()
    assert res.capability_id == "api_testing"
    assert res.metadata["endpoint_count"] == 2
    ep0 = res.discovered_artifacts["endpoints"][0]
    assert "supersecret-jwt" not in str(ep0["headers_template"])
    assert "secret-q" not in ep0["full_url"]


def test_generate_scenarios_delegates_and_preserves_rag_metadata():
    fake_tc = SimpleNamespace(
        id=101,
        title="[BE-001] List users requires auth",
        description="Verify GET /api/v1/users rejects unauthenticated requests",
        category="auth",
        severity="high",
        is_destructive=False,
        expected_result="Returns 401",
        approval_status="pending",
        structured_definition={
            "test_case_id": "BE-001",
            "priority": "P1",
            "preconditions": ["Valid base URL"],
            "request": {"method": "GET", "path": "/api/v1/users"},
            "assertions": {"expected_status_codes": [401]},
            "rag_metadata": {
                "rag_used": True,
                "rag_retrieval_method": "hybrid",
                "rag_attribution": [{"document_id": 2, "chunk_id": 12}],
                "rag_confidence": 0.81,
                "assumptions": ["Endpoint enforces bearer auth"],
            },
        },
    )
    gen_svc = MagicMock()
    gen_svc.generate_backend_tests.return_value = [fake_tc]

    cap = ApiTestingCapability(
        db=MagicMock(),
        generator_service_factory=lambda db, **kw: gen_svc,
    )
    disc_res = cap.discover(
        CapabilityDiscoveryInput(
            project_id=9,
            target_url="https://api.example.test",
            options={"project": _sample_project(), "endpoints": _sample_endpoints(), "allow_local": True},
        )
    )
    gen_res = cap.generate_scenarios(
        CapabilityGenerationInput(
            project_id=9,
            discovery_result=disc_res,
            max_cases=5,
            focus="auth",
            rag_enabled=True,
            options={"project": _sample_project()},
        )
    )
    gen_svc.generate_backend_tests.assert_called_once()
    assert len(gen_res.scenarios) == 1
    assert gen_res.rag_used is True
    assert gen_res.rag_retrieval_method == "hybrid"
    assert gen_res.rag_confidence == 0.81
    assert gen_res.assumptions == ["Endpoint enforces bearer auth"]


def test_validate_enforces_endpoint_grounding_schema_and_policy():
    cap = ApiTestingCapability()
    disc_res = cap.discover(
        CapabilityDiscoveryInput(
            project_id=9,
            target_url="https://api.example.test",
            options={"project": _sample_project(), "endpoints": _sample_endpoints(), "allow_local": True},
        )
    )

    valid_sc = {
        "test_case_id": "BE-001",
        "title": "List users",
        "description": "Verify GET /api/v1/users",
        "category": "functional",
        "priority": "P1",
        "severity": "medium",
        "request": {"method": "GET", "path": "/api/v1/users"},
        "assertions": {"expected_status_codes": [200]},
        "expected_result": "Returns 200 OK",
        "approval_status": "approved",
    }
    bad_endpoint_sc = {
        **valid_sc,
        "test_case_id": "BE-002",
        "request": {"method": "POST", "path": "/api/v1/undiscovered"},
    }

    val_res = cap.validate([valid_sc, bad_endpoint_sc], disc_res)
    assert val_res.is_valid is False
    assert len(val_res.valid_scenarios) == 1
    assert len(val_res.rejected_scenarios) == 1
    assert any("undiscovered endpoint" in e for e in val_res.errors)

    # Destructive scenario blocked without confirm_destructive=True when project policy is checked
    destructive_sc = {
        **valid_sc,
        "test_case_id": "BE-003",
        "is_destructive": True,
        "request": {"method": "DELETE", "path": "/api/v1/users/1"},
    }
    disc_with_policy = disc_res.model_copy(
        update={"metadata": {"project": _sample_project(), "confirm_destructive": False}}
    )
    val_destr = cap.validate([destructive_sc], disc_with_policy)
    assert val_destr.is_valid is False
    assert any("destructive" in e.lower() for e in val_destr.errors)


def test_execute_enforces_policy_delegates_to_api_executor_and_redacts():
    from datetime import datetime, timezone

    project = _sample_project()
    approved_tc = SimpleNamespace(
        id=101,
        project_id=9,
        module_type="backend",
        target_identifier="GET /api/v1/users",
        is_destructive=False,
        expected_result="Returns 200 OK",
        approval_status="approved",
        approved_at=datetime.now(timezone.utc),
    )
    unapproved_tc = SimpleNamespace(
        id=102,
        project_id=9,
        module_type="backend",
        target_identifier="GET /api/v1/users",
        is_destructive=False,
        expected_result="Returns 200 OK",
        approval_status="pending",
        approved_at=None,
    )

    fake_result = SimpleNamespace(
        id=501,
        status="failed",
        duration_ms=145,
        error_description="Authorization: Bearer raw-token-999 failed with password=pw-secret",
        api_request_sent={
            "method": "GET",
            "url": "https://api.example.test/api/v1/users?access_token=tok-123",
            "headers": {"Authorization": "Bearer raw-token-999"},
        },
        api_response_received={"status": 500, "body": {"token": "resp-tok"}},
    )
    fake_run = SimpleNamespace(id=301, passed_tests=0, results=[fake_result])
    fake_executor = MagicMock()
    fake_executor.execute_run.return_value = fake_run

    cap = ApiTestingCapability(db=MagicMock(), executor_factory=lambda db: fake_executor)

    # Unapproved case must be rejected before executor runs
    with pytest.raises(ExecutionPolicyError):
        cap.execute(
            CapabilityExecutionInput(
                project_id=9,
                target_url="https://api.example.test",
                scenario={"test_case_id": "BE-002"},
                options={"project": project, "test_case": unapproved_tc, "test_run": fake_run},
            )
        )
    fake_executor.execute_run.assert_not_called()

    # Approved case executes and redacts secrets
    exec_res = cap.execute(
        CapabilityExecutionInput(
            project_id=9,
            target_url="https://api.example.test",
            scenario={"test_case_id": "BE-001"},
            allow_local=True,
            options={
                "project": project,
                "test_case": approved_tc,
                "test_run": fake_run,
                "auth_profile": SimpleNamespace(id=4),
            },
        )
    )
    fake_executor.execute_run.assert_called_once()
    assert exec_res.execution_state == "COMPLETED"
    assert exec_res.functional_outcome == "FAILED"
    assert exec_res.bug_classification == "POTENTIAL_BUG"
    assert "raw-token-999" not in (exec_res.error_message or "")
    assert "pw-secret" not in (exec_res.error_message or "")
    assert "tok-123" not in (exec_res.final_url or "")
    assert "raw-token-999" not in str(exec_res.details)

    summary = cap.summarize_for_report([exec_res])
    assert summary["total_cases"] == 1
    assert summary["failed"] == 1
