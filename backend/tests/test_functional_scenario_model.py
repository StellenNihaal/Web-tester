from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.schemas.test_generation import (
    BackendAssertion,
    BackendGeneratedCase,
    BackendRequestSpec,
    FrontendActionStep,
    FrontendGeneratedCase,
)
from app.testing_library import (
    FUNCTIONAL_SCENARIO_SCHEMA_VERSION,
    ExpectedResult,
    FunctionalTestCase,
    FunctionalTestExecutionRecord,
    FunctionalTestSuite,
    SecretReference,
    TestData,
    TestDependency,
    TestPrecondition,
    TestStep,
    functional_case_from_backend,
    functional_case_from_frontend,
    functional_case_from_test_case_record,
)


def _sample_workflow_case(cid: str = "QW-WF-001", deps: list[TestDependency] | None = None) -> FunctionalTestCase:
    return FunctionalTestCase(
        test_case_id=cid,
        module="queue_management",
        feature="booking_and_checkin",
        title="Staff books appointment via UI and verifies queue API state",
        description="End-to-end combined UI + API workflow across roles and multi-branch config.",
        priority="P0",
        severity="critical",
        test_type="workflow",
        execution_scope="combined",
        user_role="branch_receptionist",
        configuration={"timezone": "UTC", "multi_branch": True},
        preconditions=[
            TestPrecondition(
                precondition_id="PRE-1",
                description="Branch receptionist authenticated",
                precondition_type="auth",
                required_role="branch_receptionist",
            )
        ],
        steps=[
            TestStep(
                step_number=1,
                action="navigate",
                scope="frontend",
                description="Open booking page",
                target="/bookings/new",
                expected_outcome="Booking form renders",
            ),
            TestStep(
                step_number=2,
                action="fill",
                scope="frontend",
                description="Enter synthetic visitor email",
                target="#visitor-email",
                input_data={"email": "qa+visitor@example.test"},
                secret_refs=[SecretReference(secret_ref="{{RECEPTIONIST_TOKEN}}", purpose="session")],
                expected_outcome="Email accepted",
            ),
            TestStep(
                step_number=3,
                action="api_request",
                scope="backend",
                description="Verify queue entry created via API",
                target="/api/v1/queues/active",
                endpoint_method="GET",
                expected_outcome="Queue entry returned with status 200",
            ),
        ],
        test_data=TestData(
            data_id="TD-01",
            label="Synthetic booking",
            is_synthetic=True,
            inputs={"visitor_email": "qa+visitor@example.test"},
            secret_refs=[SecretReference(secret_ref="vault:receptionist_password", purpose="login")],
        ),
        expected_results=[
            ExpectedResult(
                expected_id="EXP-1",
                summary="Booking created and visible in active queue API",
                outcome_type="business_state",
                expected_status_codes=[200],
            )
        ],
        dependencies=deps or [],
        capability_id="form_testing",
        source_discovery_refs=[{"type": "route", "route_path": "/bookings/new"}],
    )


def test_valid_multistep_workflow_serialization_and_structured_definition_roundtrip():
    tc = _sample_workflow_case()
    assert tc.schema_version == FUNCTIONAL_SCENARIO_SCHEMA_VERSION

    sdef = tc.to_structured_definition()
    assert sdef["schema_version"] == FUNCTIONAL_SCENARIO_SCHEMA_VERSION
    assert "functional_scenario" in sdef

    restored = FunctionalTestCase.from_structured_definition(sdef)
    assert restored == tc

    suite = FunctionalTestSuite(
        suite_id="suite-qw-01",
        project_id=10,
        name="Qwaiting Master Workflow Suite",
        capability_id="form_testing",
        test_cases=[tc],
    )
    raw_json = suite.to_json()
    suite_back = FunctionalTestSuite.from_json(raw_json)
    assert suite_back == suite


def test_execution_record_is_separate_from_definition():
    tc = _sample_workflow_case()
    assert not hasattr(tc, "actual_result")
    assert not hasattr(tc, "duration_ms")

    exec_rec = FunctionalTestExecutionRecord(
        test_case_id=tc.test_case_id,
        execution_state="COMPLETED",
        functional_outcome="PASSED",
        actual_result="Queue entry #44 verified",
        duration_ms=1240,
        evidence_refs=[{"artifact_type": "screenshot", "file_path": "shot.png"}],
    )
    assert exec_rec.to_redacted_dict()["functional_outcome"] == "PASSED"


def test_invalid_steps_missing_expected_results_and_dependencies():
    base = _sample_workflow_case()

    # Empty steps
    with pytest.raises(ValidationError):
        FunctionalTestCase(**{**base.model_dump(), "steps": []})

    # Out-of-order steps
    s1, s2, s3 = base.steps
    with pytest.raises(ValidationError, match="ascending step_number"):
        FunctionalTestCase(**{**base.model_dump(), "steps": [s2, s1, s3]})

    # Duplicate step_number
    with pytest.raises(ValidationError, match="unique"):
        FunctionalTestCase(**{**base.model_dump(), "steps": [s1, s1]})

    # Missing expected_results
    with pytest.raises(ValidationError):
        FunctionalTestCase(**{**base.model_dump(), "expected_results": []})

    # Self-dependency rejected
    with pytest.raises(ValidationError, match="depend on itself"):
        _sample_workflow_case(
            cid="QW-001",
            deps=[TestDependency(dependency_type="test_case", target_id="QW-001")],
        )

    # Circular dependency and duplicate IDs rejected in FunctionalTestSuite
    c1 = _sample_workflow_case(
        cid="QW-001",
        deps=[TestDependency(dependency_type="test_case", target_id="QW-002")],
    )
    c2 = _sample_workflow_case(
        cid="QW-002",
        deps=[TestDependency(dependency_type="test_case", target_id="QW-001")],
    )
    with pytest.raises(ValidationError, match="Circular test_case dependency"):
        FunctionalTestSuite(suite_id="s1", name="Cycle", test_cases=[c1, c2])

    with pytest.raises(ValidationError, match="duplicate test_case_id"):
        FunctionalTestSuite(suite_id="s2", name="Dup", test_cases=[base, base])


def test_rejects_raw_credentials_and_allows_secret_references():
    with pytest.raises(ValidationError, match="Raw credential value"):
        TestData(inputs={"password": "MyRealPassword123!"})

    with pytest.raises(ValidationError, match="Raw secret or bearer token"):
        TestStep(
            step_number=1,
            action="api_request",
            description="Call API",
            input_data={"header": "Bearer supersecrettoken12345"},
            expected_outcome="200 OK",
        )

    safe_data = TestData(
        inputs={"password": "{{AUTH_PASSWORD}}", "email": "qa@example.test"},
        secret_refs=[SecretReference(secret_ref="{{AUTH_PASSWORD}}", purpose="login")],
    )
    assert safe_data.inputs["password"] == "{{AUTH_PASSWORD}}"


def test_legacy_frontend_backend_and_db_record_conversions():
    fe_case = FrontendGeneratedCase(
        test_case_id="FE-010",
        title="Login form loads",
        description="Verify /login renders",
        category="functional",
        priority="P1",
        severity="high",
        target_route="/login",
        preconditions=["App reachable"],
        steps=[FrontendActionStep(action="navigate", url="/login")],
        expected_result="Login form visible",
        rag_used=True,
        rag_confidence=0.81,
    )
    fe_func = functional_case_from_frontend(fe_case, capability_id="form_testing")
    assert fe_func.execution_scope == "frontend"
    assert fe_func.capability_id == "form_testing"
    assert fe_func.rag_metadata["rag_used"] is True

    be_case = BackendGeneratedCase(
        test_case_id="BE-010",
        title="Delete item requires auth",
        description="Verify DELETE /api/v1/items/1",
        category="security",
        priority="P0",
        severity="critical",
        is_destructive=True,
        request=BackendRequestSpec(method="DELETE", path="/api/v1/items/1"),
        assertions=BackendAssertion(expected_status_codes=[401, 403]),
        expected_result="Returns 401/403",
    )
    be_func = functional_case_from_backend(be_case, capability_id="api_testing")
    assert be_func.execution_scope == "backend"
    assert be_func.is_destructive is True
    assert be_func.test_type == "security"

    legacy_db_record = SimpleNamespace(
        module_type="backend",
        title="[BE-099] Legacy Record",
        description="Legacy test case",
        category="functional",
        severity="medium",
        is_destructive=False,
        target_identifier="GET /api/v1/health",
        expected_result="Returns 200",
        structured_definition={
            "schema_version": "1.0",
            "test_case_id": "BE-099",
            "priority": "P2",
            "preconditions": [],
            "request": {"method": "GET", "path": "/api/v1/health"},
            "assertions": {"expected_status_codes": [200]},
        },
    )
    converted = functional_case_from_test_case_record(legacy_db_record)
    assert converted.test_case_id == "BE-099"
    assert converted.steps[0].endpoint_method == "GET"
