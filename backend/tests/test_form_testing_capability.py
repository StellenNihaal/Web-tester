from datetime import datetime, timezone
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
from app.testing_library.capabilities.form_testing import (
    FORM_TESTING_METADATA,
    FormTestingCapability,
    register_form_testing_capability,
)


def _sample_project(*, env: str = "staging") -> SimpleNamespace:
    return SimpleNamespace(
        id=15,
        owner_id=4,
        base_url="https://app.example.test",
        allowed_domains=["app.example.test"],
        environment_type=env,
        target_verified=True,
    )


def _sample_pages() -> list[SimpleNamespace]:
    return [
        SimpleNamespace(
            id=1,
            route_path="/contact",
            url="https://app.example.test/contact",
            title="Contact Us",
            http_status=200,
            requires_auth=False,
            interactive_elements={
                "forms": [
                    {
                        "selector": "#contact-form",
                        "inputs": [
                            {"name": "email", "id": "email", "selector": "#email", "type": "email", "required": True},
                            {"name": "message", "id": "message", "selector": "#message", "type": "textarea", "required": True},
                        ],
                    }
                ],
                "buttons": [{"selector": "#submit-btn", "text": "Send"}],
            },
        )
    ]


def test_explicit_registration_and_metadata():
    reg = CapabilityRegistry()
    assert reg.list_all() == []

    meta = register_form_testing_capability(reg)
    assert meta == FORM_TESTING_METADATA
    assert meta.capability_id == "form_testing"
    assert meta.module_type == "frontend"
    assert meta.rag_scope == "frontend"
    assert meta.requires_approval is True
    assert meta.supports_destructive is True
    assert isinstance(reg.get("form_testing"), TestingCapability)


def test_discover_delegates_to_analyze_fn_and_validates_target():
    analyzed_page = _sample_pages()[0]
    analyze_fn = MagicMock(return_value=analyzed_page)
    cap = FormTestingCapability(analyze_fn=analyze_fn)
    project = _sample_project()

    with pytest.raises(TargetValidationError):
        cap.discover(
            CapabilityDiscoveryInput(
                project_id=15,
                target_url="http://127.0.0.1:5173/contact",
                options={"project": project, "page": MagicMock()},
            )
        )

    fake_page = MagicMock()
    res = cap.discover(
        CapabilityDiscoveryInput(
            project_id=15,
            target_url="https://app.example.test/contact",
            options={"project": project, "page": fake_page, "allow_local": True},
        )
    )
    analyze_fn.assert_called_once()
    assert res.capability_id == "form_testing"
    assert res.metadata["form_count"] == 1
    assert "#email" in res.discovered_artifacts["selectors"]
    assert "#submit-btn" in res.discovered_artifacts["selectors"]


def test_generate_scenarios_delegates_and_preserves_rag_metadata():
    fake_tc = SimpleNamespace(
        id=201,
        title="[FE-001] Contact form rejects invalid email",
        description="Verify #contact-form shows email validation error",
        category="validation",
        severity="high",
        is_destructive=False,
        target_identifier="/contact",
        expected_result="Email validation message displayed",
        approval_status="pending",
        structured_definition={
            "test_case_id": "FE-001",
            "priority": "P1",
            "preconditions": ["Page loaded"],
            "start_url": "/contact",
            "steps": [
                {"action": "navigate", "url": "/contact"},
                {"action": "fill", "selector": "#email", "value": "invalid-email"},
                {"action": "click", "selector": "#submit-btn"},
            ],
            "checks": {"fail_on_console_error": True},
            "rag_metadata": {
                "rag_used": True,
                "rag_retrieval_method": "hybrid",
                "rag_attribution": [{"document_id": 3, "chunk_id": 31}],
                "rag_confidence": 0.79,
                "assumptions": ["HTML5 or client validation active"],
            },
        },
    )
    gen_svc = MagicMock()
    gen_svc.generate_frontend_tests.return_value = [fake_tc]

    cap = FormTestingCapability(
        db=MagicMock(),
        generator_service_factory=lambda db, **kw: gen_svc,
    )
    disc_res = cap.discover(
        CapabilityDiscoveryInput(
            project_id=15,
            target_url="https://app.example.test/contact",
            options={"project": _sample_project(), "pages": _sample_pages(), "allow_local": True},
        )
    )
    gen_res = cap.generate_scenarios(
        CapabilityGenerationInput(
            project_id=15,
            discovery_result=disc_res,
            max_cases=5,
            rag_enabled=True,
            options={"project": _sample_project()},
        )
    )
    gen_svc.generate_frontend_tests.assert_called_once()
    assert len(gen_res.scenarios) == 1
    assert gen_res.rag_used is True
    assert gen_res.rag_confidence == 0.79
    assert gen_res.assumptions == ["HTML5 or client validation active"]


def test_validate_enforces_route_and_form_selector_grounding_and_policy():
    cap = FormTestingCapability()
    disc_res = cap.discover(
        CapabilityDiscoveryInput(
            project_id=15,
            target_url="https://app.example.test/contact",
            options={"project": _sample_project(), "pages": _sample_pages(), "allow_local": True},
        )
    )

    valid_sc = {
        "test_case_id": "FE-001",
        "title": "Submit valid contact form",
        "description": "Fill #email and #message",
        "category": "functional",
        "priority": "P1",
        "severity": "medium",
        "target_route": "/contact",
        "steps": [
            {"action": "navigate", "url": "/contact"},
            {"action": "fill", "selector": "#email", "value": "qa@example.test"},
            {"action": "click", "selector": "#submit-btn"},
        ],
        "expected_result": "Form submitted",
        "approval_status": "approved",
    }
    bad_sel_sc = {
        **valid_sc,
        "test_case_id": "FE-002",
        "steps": [
            {"action": "navigate", "url": "/contact"},
            {"action": "fill", "selector": "#invented-field", "value": "x"},
        ],
    }

    val_res = cap.validate([valid_sc, bad_sel_sc], disc_res)
    assert val_res.is_valid is False
    assert len(val_res.valid_scenarios) == 1
    assert len(val_res.rejected_scenarios) == 1
    assert any("undiscovered form selector '#invented-field'" in e for e in val_res.errors)

    # Destructive form submission blocked without confirm_destructive=True
    destructive_sc = {**valid_sc, "test_case_id": "FE-003", "is_destructive": True}
    disc_policy = disc_res.model_copy(
        update={"metadata": {"project": _sample_project(), "confirm_destructive": False}}
    )
    val_destr = cap.validate([destructive_sc], disc_policy)
    assert val_destr.is_valid is False


def test_execute_enforces_approval_delegates_to_frontend_executor_and_redacts():
    project = _sample_project()
    approved_tc = SimpleNamespace(
        id=201,
        project_id=15,
        module_type="frontend",
        target_identifier="/contact",
        is_destructive=False,
        expected_result="Form submitted",
        approval_status="approved",
        approved_at=datetime.now(timezone.utc),
    )
    unapproved_tc = SimpleNamespace(
        id=202,
        project_id=15,
        module_type="frontend",
        target_identifier="/contact",
        is_destructive=False,
        expected_result="Form submitted",
        approval_status="pending",
        approved_at=None,
    )

    fake_art = SimpleNamespace(artifact_type="screenshot", file_path="runs/1/shot.png")
    fake_result = SimpleNamespace(
        id=701,
        status="failed",
        duration_ms=850,
        error_description="Submission failed with token=secret-form-tok",
        console_errors=[],
        network_errors=[],
        artifacts=[fake_art],
    )
    fake_run = SimpleNamespace(id=401, passed_tests=0, results=[fake_result])
    fake_executor = MagicMock()
    fake_executor.execute_run.return_value = fake_run

    cap = FormTestingCapability(db=MagicMock(), executor_factory=lambda db: fake_executor)

    with pytest.raises(ExecutionPolicyError):
        cap.execute(
            CapabilityExecutionInput(
                project_id=15,
                target_url="https://app.example.test/contact",
                scenario={"test_case_id": "FE-002"},
                options={"project": project, "test_case": unapproved_tc, "test_run": fake_run},
            )
        )
    fake_executor.execute_run.assert_not_called()

    exec_res = cap.execute(
        CapabilityExecutionInput(
            project_id=15,
            target_url="https://app.example.test/contact?token=url-tok",
            scenario={"test_case_id": "FE-001"},
            allow_local=True,
            options={"project": project, "test_case": approved_tc, "test_run": fake_run},
        )
    )
    fake_executor.execute_run.assert_called_once()
    assert exec_res.execution_state == "COMPLETED"
    assert exec_res.functional_outcome == "FAILED"
    assert exec_res.bug_classification == "POTENTIAL_BUG"
    assert "secret-form-tok" not in (exec_res.error_message or "")
    assert "url-tok" not in (exec_res.final_url or "")
    assert exec_res.evidence_refs[0]["artifact_type"] == "screenshot"

    summary = cap.summarize_for_report([exec_res])
    assert summary["total_cases"] == 1
    assert summary["failed"] == 1
