from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.schemas.auto_signup import (
    AutoSignupBatchApproval,
    AutoSignupExecutionResult,
    AutoSignupValidationErrorItem,
    SignupFieldSchema,
    SignupFormSchema,
)
from app.schemas.rag import RAGRetrievalResult, RetrievedKnowledgeChunk
from app.security.target_validation import TargetValidationError
from app.services.auto_signup_executor import AutoSignupAuthorizationError
from app.testing_library import (
    CapabilityDiscoveryInput,
    CapabilityExecutionInput,
    CapabilityGenerationInput,
    CapabilityRegistry,
    TestingCapability,
)
from app.testing_library.capabilities.auto_signup import (
    AUTO_SIGNUP_METADATA,
    AutoSignupCapability,
    register_auto_signup_capability,
)


def _sample_project(*, env: str = "staging", owner_id: int = 10) -> SimpleNamespace:
    return SimpleNamespace(
        id=42,
        owner_id=owner_id,
        allowed_domains=["app.example.test"],
        environment_type=env,
        target_verified=True,
    )


def _sample_form() -> SignupFormSchema:
    return SignupFormSchema(
        page_url="https://app.example.test/signup",
        form_id="signup-form",
        fields=[
            SignupFieldSchema(
                name="email",
                field_type="email",
                semantic_type="email",
                required=True,
                label="Email",
            ),
            SignupFieldSchema(
                name="password",
                field_type="password",
                semantic_type="password",
                required=True,
                label="Password",
            ),
            SignupFieldSchema(
                name="full_name",
                field_type="text",
                semantic_type="name",
                required=False,
                label="Full Name",
            ),
        ],
    )


def _sample_approval(
    scenario_ids: list[str],
    *,
    user_id: int = 10,
    env: str = "staging",
) -> AutoSignupBatchApproval:
    now = datetime.now(timezone.utc)
    return AutoSignupBatchApproval(
        batch_id="batch-001",
        project_id=42,
        target_url="https://app.example.test/signup",
        target_domain="app.example.test",
        environment_type=env,  # type: ignore[arg-type]
        approved_scenario_ids=scenario_ids,
        requested_by_user_id=user_id,
        approved_by_user_id=user_id,
        approved_at=now,
        expires_at=now + timedelta(hours=1),
    )


def test_explicit_registration_and_metadata():
    reg = CapabilityRegistry()
    assert reg.list_all() == []

    meta = register_auto_signup_capability(reg)
    assert meta == AUTO_SIGNUP_METADATA
    assert meta.capability_id == "auto_signup"
    assert meta.module_type == "frontend"
    assert meta.rag_scope == "auto_signup"
    assert meta.requires_approval is True
    assert isinstance(reg.get("auto_signup"), TestingCapability)


def test_discover_delegates_and_enforces_target_validation():
    form = _sample_form()
    discover_fn = MagicMock(return_value=form)
    cap = AutoSignupCapability(discover_fn=discover_fn)
    project = _sample_project()

    with pytest.raises(TargetValidationError):
        cap.discover(
            CapabilityDiscoveryInput(
                project_id=42,
                target_url="http://127.0.0.1:8080/signup",
                options={"project": project, "page": MagicMock()},
            )
        )

    fake_page = MagicMock()
    res = cap.discover(
        CapabilityDiscoveryInput(
            project_id=42,
            target_url="https://app.example.test/signup",
            options={"project": project, "page": fake_page, "max_steps": 3, "allow_local": True},
        )
    )
    discover_fn.assert_called_once_with(fake_page, max_steps=3, probe_dynamic=True)
    assert res.capability_id == "auto_signup"
    assert res.discovered_artifacts["form_schema"]["form_id"] == "signup-form"


def test_generate_scenarios_delegates_with_rag_and_handles_missing_schema():
    form = _sample_form()
    chunk = RetrievedKnowledgeChunk(
        document_id=5,
        chunk_id=55,
        qdrant_point_id="pt-55",
        title="Signup Edge Cases",
        version="1.0",
        source_name="WT QA",
        source_ref="wt#signup",
        category="edge_cases",
        applicable_scope="auto_signup",
        trust_level="curated_official",
        content_hash="h55",
        content="Validate email format and password rules.",
        formatted_reference="[UNTRUSTED_QA_KNOWLEDGE]Validate email[/UNTRUSTED_QA_KNOWLEDGE]",
        vector_score=0.89,
        rrf_score=0.032,
        final_score=0.045,
        retrieval_sources=["vector", "bm25"],
    )
    retriever = MagicMock()
    retriever.retrieve.return_value = RAGRetrievalResult(
        query_hash="q1", retrieval_method="hybrid", chunks=[chunk]
    )
    llm = MagicMock()
    llm.generate_json.side_effect = [
        '{"suggestions": [{"field_name": "full_name", "valid_value": "QA Tester", "invalid_values": ["  "]}]}',
        '{"scenarios": [{"category": "negative", "description": "Whitespace name", "target_field": "full_name", "field_value": "  ", "validation_condition": "whitespace"}]}',
    ]

    cap = AutoSignupCapability(
        llm_client=llm,
        rag_retriever=retriever,
        discover_fn=lambda page, **kw: form,
    )
    disc_res = cap.discover(
        CapabilityDiscoveryInput(
            project_id=42,
            target_url="https://app.example.test/signup",
            options={"project": _sample_project(), "page": MagicMock(), "allow_local": True},
        )
    )
    gen_res = cap.generate_scenarios(
        CapabilityGenerationInput(
            project_id=42,
            discovery_result=disc_res,
            use_ai=True,
            rag_enabled=True,
        )
    )
    assert len(gen_res.scenarios) >= 2
    assert gen_res.rag_used is True
    assert gen_res.rag_retrieval_method == "hybrid"
    assert gen_res.rag_attribution[0]["chunk_id"] == 55

    bad_disc = disc_res.model_copy(update={"discovered_artifacts": {}})
    with pytest.raises(ValueError, match="form_schema"):
        cap.generate_scenarios(CapabilityGenerationInput(project_id=42, discovery_result=bad_disc))


def test_validate_rejects_undiscovered_fields_and_auth_or_delivery_violations():
    form = _sample_form()
    cap = AutoSignupCapability(discover_fn=lambda page, **kw: form)
    disc_res = cap.discover(
        CapabilityDiscoveryInput(
            project_id=42,
            target_url="https://app.example.test/signup",
            options={"project": _sample_project(), "page": MagicMock(), "allow_local": True},
        )
    )
    gen_res = cap.generate_scenarios(
        CapabilityGenerationInput(project_id=42, discovery_result=disc_res, use_ai=False)
    )

    # Undiscovered field rejected
    bad_sc = dict(gen_res.scenarios[0])
    bad_sc["field_values"] = {"nonexistent_field": "x"}
    val_bad = cap.validate([bad_sc], disc_res)
    assert val_bad.is_valid is False
    assert len(val_bad.rejected_scenarios) == 1

    # Valid scenario with matching approval passes
    sc0 = gen_res.scenarios[0]
    approval = _sample_approval([sc0["scenario_id"]])
    disc_with_auth = disc_res.model_copy(
        update={
            "metadata": {
                "project": _sample_project(),
                "approval": approval,
                "user_id": 10,
                "allow_local": True,
            }
        }
    )
    val_ok = cap.validate([sc0], disc_with_auth)
    assert val_ok.is_valid is True
    assert len(val_ok.valid_scenarios) == 1

    # Wrong user fails authorization
    disc_wrong_user = disc_res.model_copy(
        update={
            "metadata": {
                "project": _sample_project(),
                "approval": approval,
                "user_id": 999,
                "allow_local": True,
            }
        }
    )
    val_unauth = cap.validate([sc0], disc_wrong_user)
    assert val_unauth.is_valid is False
    assert any("does not match" in e or "belongs to user" in e for e in val_unauth.errors)


def test_execute_single_scenario_normalizes_scrubs_and_summarizes():
    form = _sample_form()
    cap_gen = AutoSignupCapability(discover_fn=lambda page, **kw: form)
    disc_res = cap_gen.discover(
        CapabilityDiscoveryInput(
            project_id=42,
            target_url="https://app.example.test/signup",
            options={"project": _sample_project(), "page": MagicMock(), "allow_local": True},
        )
    )
    gen_res = cap_gen.generate_scenarios(
        CapabilityGenerationInput(project_id=42, discovery_result=disc_res, use_ai=False)
    )
    sc0 = gen_res.scenarios[0]
    secret_pw = sc0["field_values"]["password"]
    approval = _sample_approval([sc0["scenario_id"]])

    now = datetime.now(timezone.utc)
    fake_exec_result = AutoSignupExecutionResult(
        scenario_id=sc0["scenario_id"],
        dataset_id=sc0["dataset_id"],
        execution_state="COMPLETED",
        functional_outcome="FAILED",
        outcome_classification="EXPECTED_SUCCESS",
        expected_outcome="Account created",
        actual_outcome=f"Echoed password {secret_pw}",
        submission_attempted=True,
        account_creation_confirmed="not_confirmed",
        validation_errors=[AutoSignupValidationErrorItem(field="email", message="Err", source="server")],
        affected_fields=["email"],
        final_url="https://app.example.test/signup?token=secret-tok",
        evidence_references=[{"artifact_type": "screenshot", "path": "shot.png"}],
        started_at=now,
        finished_at=now + timedelta(seconds=2),
        error_details=f"Failed with {secret_pw}",
    )
    fake_executor = MagicMock()
    fake_executor.execute_scenario.return_value = fake_exec_result

    cap = AutoSignupCapability(executor_factory=lambda: fake_executor)
    exec_res = cap.execute(
        CapabilityExecutionInput(
            project_id=42,
            target_url="https://app.example.test/signup",
            scenario=sc0,
            discovery_result=disc_res,
            allow_local=True,
            options={"project": _sample_project(), "approval": approval, "user_id": 10},
        )
    )
    assert exec_res.execution_state == "COMPLETED"
    assert exec_res.functional_outcome == "FAILED"
    assert exec_res.bug_classification == "POTENTIAL_BUG"
    assert secret_pw not in (exec_res.actual_outcome or "")
    assert secret_pw not in (exec_res.error_message or "")
    assert "secret-tok" not in (exec_res.final_url or "")
    assert exec_res.evidence_refs[0]["artifact_type"] == "screenshot"

    report_summary = cap.summarize_for_report([exec_res])
    assert report_summary["total_scenarios"] == 1
    assert report_summary["failed"] == 1


def test_execute_enforces_authorization_and_supports_batch_delegation():
    form = _sample_form()
    cap_gen = AutoSignupCapability(discover_fn=lambda page, **kw: form)
    disc_res = cap_gen.discover(
        CapabilityDiscoveryInput(
            project_id=42,
            target_url="https://app.example.test/signup",
            options={"project": _sample_project(), "page": MagicMock(), "allow_local": True},
        )
    )
    gen_res = cap_gen.generate_scenarios(
        CapabilityGenerationInput(project_id=42, discovery_result=disc_res, use_ai=False)
    )
    sc0 = gen_res.scenarios[0]
    approval = _sample_approval([sc0["scenario_id"]])

    # Missing approval rejected
    with pytest.raises(AutoSignupAuthorizationError):
        cap_gen.execute(
            CapabilityExecutionInput(
                project_id=42,
                target_url="https://app.example.test/signup",
                scenario=sc0,
                discovery_result=disc_res,
                options={"project": _sample_project()},
            )
        )

    # Batch mode delegates to AutoSignupBatchService.create_and_queue_batch
    fake_job = SimpleNamespace(
        id=88,
        status="queued",
        result_reference={"batch_id": "batch-001", "batch_status": "QUEUED"},
    )
    fake_batch_svc = MagicMock()
    fake_batch_svc.create_and_queue_batch.return_value = fake_job
    cap_batch = AutoSignupCapability(
        db=MagicMock(),
        batch_service_factory=lambda db: fake_batch_svc,
    )
    batch_res = cap_batch.execute(
        CapabilityExecutionInput(
            project_id=42,
            target_url="https://app.example.test/signup",
            scenario=sc0,
            discovery_result=disc_res,
            options={
                "project": _sample_project(),
                "approval": approval,
                "user_id": 10,
                "batch_mode": True,
                "scenarios": [sc0],
            },
        )
    )
    assert batch_res.execution_state == "QUEUED"
    assert batch_res.details["job_id"] == 88
    fake_batch_svc.create_and_queue_batch.assert_called_once()
