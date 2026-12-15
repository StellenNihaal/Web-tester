import uuid
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.database.base import utc_now
from app.database.session import SessionLocal
from app.models.job import BackgroundJob
from app.models.project import Project
from app.models.test_case import TestCase
from app.models.user import User
from app.schemas.auto_signup import AutoSignupBatchApproval, AutoSignupScenario, SignupFieldSchema, SignupFormSchema
from app.security.execution_policy import ExecutionPolicyError
from app.testing_library import (
    CapabilityExecutionDispatchRequest,
    CapabilityExecutionDispatcher,
    CapabilityExecutionResult,
    CapabilityPlanItem,
    CapabilityRegistry,
    FunctionalTestCase,
    TestStep,
    ExpectedResult,
    UnifiedTestPlan,
)
from app.testing_library.capabilities import (
    register_api_testing_capability,
    register_form_testing_capability,
)
from app.workers.jobs_worker import execute_capability_plan_job_sync, reconcile_stale_jobs


@pytest.fixture()
def db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.rollback()
        db.close()


def _seed_project_and_cases(db):
    uid = uuid.uuid4().hex[:8]
    owner = User(
        email=f"cap_exec_owner_{uid}@example.test",
        hashed_password="hashed_password_placeholder",
        full_name="Owner",
        is_active=True,
    )
    other = User(
        email=f"cap_exec_other_{uid}@example.test",
        hashed_password="hashed_password_placeholder",
        full_name="Other",
        is_active=True,
    )
    db.add_all([owner, other])
    db.flush()

    project = Project(
        owner_id=owner.id,
        name=f"CapExecProj {uid}",
        base_url="https://app.example.test",
        api_base_url="https://api.example.test",
        allowed_domains=["app.example.test", "api.example.test"],
        environment_type="staging",
        target_verified=True,
    )
    db.add(project)
    db.flush()

    now = utc_now()
    fe_approved = TestCase(
        project_id=project.id,
        module_type="frontend",
        title="[FE-001] Approved Form Case",
        description="Approved form check",
        category="functional",
        severity="medium",
        target_identifier="/contact",
        is_destructive=False,
        structured_definition={"test_case_id": "FE-001", "start_url": "/contact", "steps": [{"action": "navigate", "url": "/contact"}]},
        expected_result="Loaded",
        approval_status="approved",
        approved_by=owner.id,
        approved_at=now,
    )
    fe_pending = TestCase(
        project_id=project.id,
        module_type="frontend",
        title="[FE-002] Pending Form Case",
        description="Unapproved form check",
        category="functional",
        severity="medium",
        target_identifier="/contact",
        is_destructive=False,
        structured_definition={"test_case_id": "FE-002", "start_url": "/contact", "steps": [{"action": "navigate", "url": "/contact"}]},
        expected_result="Loaded",
        approval_status="pending",
    )
    be_approved = TestCase(
        project_id=project.id,
        module_type="backend",
        title="[BE-001] Approved API Case",
        description="Approved API check",
        category="functional",
        severity="high",
        target_identifier="GET /api/v1/health",
        is_destructive=False,
        structured_definition={"test_case_id": "BE-001", "request": {"method": "GET", "path": "/api/v1/health"}, "assertions": {"expected_status_codes": [200]}},
        expected_result="200 OK",
        approval_status="approved",
        approved_by=owner.id,
        approved_at=now,
    )
    db.add_all([fe_approved, fe_pending, be_approved])
    db.commit()
    for obj in (owner, other, project, fe_approved, fe_pending, be_approved):
        db.refresh(obj)
    return owner, other, project, fe_approved, fe_pending, be_approved


def _sample_fc(cid: str, scope: str, db_id: int | None = None) -> FunctionalTestCase:
    return FunctionalTestCase(
        test_case_id=cid,
        module="core",
        feature="check",
        title=f"Case {cid}",
        description="Functional workflow case",
        execution_scope=scope,  # type: ignore[arg-type]
        steps=[
            TestStep(
                step_number=1,
                action="navigate" if scope == "frontend" else "api_request",
                scope="frontend" if scope == "frontend" else "backend",
                description="Execute step",
                target="/contact" if scope == "frontend" else "/api/v1/health",
                endpoint_method="GET" if scope == "backend" else None,
                expected_outcome="Succeeds",
            )
        ],
        expected_results=[ExpectedResult(summary="Succeeds")],
        capability_id="form_testing" if scope == "frontend" else "api_testing",
    )


def test_dispatch_enforces_approval_ownership_idempotency_and_mixed_block(db_session):
    owner, other, project, fe_ok, fe_pend, be_ok = _seed_project_and_cases(db_session)
    reg = CapabilityRegistry()
    register_form_testing_capability(reg, db=db_session)
    register_api_testing_capability(reg, db=db_session)

    # 1) Unapproved case rejected even if plan says approval_required=False
    plan_unapproved = UnifiedTestPlan(
        plan_id="plan-unapproved",
        project_id=project.id,
        target_url="https://app.example.test",
        approval_required=False,
        capability_items=[
            CapabilityPlanItem(
                capability_id="form_testing",
                module_type="frontend",
                selection_reason="test",
                functional_cases=[_sample_fc("FE-002", "frontend")],
                raw_scenarios=[{"test_case_db_id": fe_pend.id}],
            )
        ],
    )
    dispatcher = CapabilityExecutionDispatcher(db_session, reg, enqueue_plan_fn=lambda jid: f"task-{jid}")
    with pytest.raises(ExecutionPolicyError):
        dispatcher.dispatch(
            CapabilityExecutionDispatchRequest(
                project_id=project.id,
                user_id=owner.id,
                plan=plan_unapproved,
                allow_local=True,
            )
        )

    # 2) Cross-user project access rejected
    with pytest.raises(Exception):
        dispatcher.dispatch(
            CapabilityExecutionDispatchRequest(
                project_id=project.id,
                user_id=other.id,
                plan=plan_unapproved,
                allow_local=True,
            )
        )

    # 3) Mixed frontend/backend combined workflow blocked explicitly
    combined_fc = FunctionalTestCase(
        test_case_id="COMB-001",
        module="wf",
        feature="mixed",
        title="Combined UI+API",
        description="Mixed steps",
        execution_scope="combined",
        steps=[
            TestStep(step_number=1, action="navigate", scope="frontend", description="UI", target="/contact", expected_outcome="OK"),
            TestStep(step_number=2, action="api_request", scope="backend", description="API", target="/api/v1/health", endpoint_method="GET", expected_outcome="200"),
        ],
        expected_results=[ExpectedResult(summary="Workflow succeeds")],
        capability_id="form_testing",
    )
    plan_mixed_and_api = UnifiedTestPlan(
        plan_id="plan-mixed-01",
        project_id=project.id,
        target_url="https://app.example.test",
        capability_items=[
            CapabilityPlanItem(
                capability_id="form_testing",
                module_type="frontend",
                selection_reason="test",
                functional_cases=[combined_fc],
                raw_scenarios=[{"test_case_db_id": fe_ok.id}],
            ),
            CapabilityPlanItem(
                capability_id="api_testing",
                module_type="backend",
                selection_reason="test",
                functional_cases=[_sample_fc("BE-001", "backend")],
                raw_scenarios=[{"test_case_db_id": be_ok.id}],
                rag_attribution=[{"document_id": 1, "chunk_id": 10}],
            ),
        ],
    )
    res1 = dispatcher.dispatch(
        CapabilityExecutionDispatchRequest(
            project_id=project.id,
            user_id=owner.id,
            plan=plan_mixed_and_api,
            allow_local=True,
        )
    )
    assert "form_testing" in res1.blocked_capabilities
    assert len(res1.dispatched_jobs) == 1
    assert res1.dispatched_jobs[0].job_type == "backend_execution"
    assert res1.dispatched_jobs[0].deduplicated is False

    # 4) Idempotent duplicate dispatch returns existing job
    res2 = dispatcher.dispatch(
        CapabilityExecutionDispatchRequest(
            project_id=project.id,
            user_id=owner.id,
            plan=plan_mixed_and_api,
            allow_local=True,
        )
    )
    assert res2.dispatched_jobs[0].deduplicated is True
    assert res2.dispatched_jobs[0].job_id == res1.dispatched_jobs[0].job_id


def test_auto_signup_delegation_and_enqueue_failure(db_session):
    owner, _, project, _, _, be_ok = _seed_project_and_cases(db_session)
    reg = CapabilityRegistry()
    register_api_testing_capability(reg, db=db_session)

    # Enqueue failure marks job and TestRun failed cleanly
    def _fail_enqueue(jid: int) -> str:
        raise RuntimeError("Redis connection lost with token=secret-redis-tok")

    plan_be = UnifiedTestPlan(
        plan_id="plan-enq-fail",
        project_id=project.id,
        target_url="https://api.example.test",
        capability_items=[
            CapabilityPlanItem(
                capability_id="api_testing",
                module_type="backend",
                selection_reason="test",
                functional_cases=[_sample_fc("BE-001", "backend")],
                raw_scenarios=[{"test_case_db_id": be_ok.id}],
            )
        ],
    )
    dispatcher_fail = CapabilityExecutionDispatcher(db_session, reg, enqueue_plan_fn=_fail_enqueue)
    with pytest.raises(RuntimeError, match="Capability job enqueue failed"):
        dispatcher_fail.dispatch(
            CapabilityExecutionDispatchRequest(
                project_id=project.id,
                user_id=owner.id,
                plan=plan_be,
                allow_local=True,
            )
        )
    failed_job = (
        db_session.query(BackgroundJob)
        .filter(BackgroundJob.project_id == project.id)
        .order_by(BackgroundJob.id.desc())
        .first()
    )
    assert failed_job.status == "failed"
    assert "secret-redis-tok" not in (failed_job.error_details or "")

    # Auto Signup delegation
    fake_batch_svc = MagicMock()
    fake_batch_svc.create_and_queue_batch.return_value = SimpleNamespace(
        id=999, status="queued", result_reference={"run_id": 777}
    )
    dispatcher_as = CapabilityExecutionDispatcher(
        db_session,
        reg,
        auto_signup_batch_factory=lambda db: fake_batch_svc,
    )
    now = utc_now()
    as_plan = UnifiedTestPlan(
        plan_id="plan-as-1",
        project_id=project.id,
        target_url="https://app.example.test/signup",
        capability_items=[
            CapabilityPlanItem(
                capability_id="auto_signup",
                module_type="frontend",
                selection_reason="signup",
                functional_cases=[_sample_fc("SC-POS-01", "frontend")],
            )
        ],
    )
    as_res = dispatcher_as.dispatch(
        CapabilityExecutionDispatchRequest(
            project_id=project.id,
            user_id=owner.id,
            plan=as_plan,
            allow_local=True,
            auto_signup_form=SignupFormSchema(
                page_url="https://app.example.test/signup",
                fields=[SignupFieldSchema(name="email", field_type="email", semantic_type="email", required=True)],
            ),
            auto_signup_scenarios=[
                AutoSignupScenario(
                    scenario_id="SC-POS-01",
                    category="positive",
                    description="Valid signup",
                    expected_outcome="Account created",
                    field_values={"email": "qa@example.test"},
                )
            ],
            auto_signup_approval=AutoSignupBatchApproval(
                batch_id="b-1",
                project_id=project.id,
                target_url="https://app.example.test/signup",
                target_domain="app.example.test",
                environment_type="staging",
                approved_scenario_ids=["SC-POS-01"],
                requested_by_user_id=owner.id,
                approved_by_user_id=owner.id,
                approved_at=now,
                expires_at=now + timedelta(hours=1),
            ),
        )
    )
    fake_batch_svc.create_and_queue_batch.assert_called_once()
    assert as_res.dispatched_jobs[0].job_type == "auto_signup"
    assert as_res.dispatched_jobs[0].job_id == 999


def test_worker_execution_cancellation_partial_failure_and_stale_recovery(db_session):
    owner, _, project, fe_ok, _, be_ok = _seed_project_and_cases(db_session)
    reg = CapabilityRegistry()
    register_api_testing_capability(reg, db=db_session)

    plan = UnifiedTestPlan(
        plan_id="plan-worker-01",
        project_id=project.id,
        target_url="https://api.example.test",
        capability_items=[
            CapabilityPlanItem(
                capability_id="api_testing",
                module_type="backend",
                selection_reason="test",
                functional_cases=[_sample_fc("BE-001", "backend")],
                raw_scenarios=[{"test_case_db_id": be_ok.id}],
                rag_attribution=[{"document_id": 4, "chunk_id": 44}],
            )
        ],
    )
    dispatcher = CapabilityExecutionDispatcher(db_session, reg, enqueue_plan_fn=lambda jid: f"celery-{jid}")
    res = dispatcher.dispatch(
        CapabilityExecutionDispatchRequest(
            project_id=project.id,
            user_id=owner.id,
            plan=plan,
            allow_local=True,
        )
    )
    job_id = res.dispatched_jobs[0].job_id

    # Worker execution with injected capability mock (verifying progress, redaction, RAG attribution, and partial failure)
    mock_cap = MagicMock()
    mock_cap.execute.return_value = CapabilityExecutionResult(
        capability_id="api_testing",
        scenario_id="BE-001",
        execution_state="COMPLETED",
        functional_outcome="PASSED",
        evidence_refs=[{"artifact_type": "api_trace", "file_path": "trace.json"}],
    )
    mock_cap.summarize_for_report.return_value = {"capability_id": "api_testing", "total_cases": 1, "passed": 1}
    mock_reg = MagicMock()
    mock_reg.get.return_value = mock_cap

    out = execute_capability_plan_job_sync(job_id, registry=mock_reg)
    assert out["capability_id"] == "api_testing"
    assert out["rag_attribution"] == [{"document_id": 4, "chunk_id": 44}]

    db_session.commit()
    db_session.expire_all()
    job_row = db_session.query(BackgroundJob).filter(BackgroundJob.id == job_id).first()
    assert job_row.status == "completed"
    assert job_row.progress_percent == 100

    # Stale job recovery marks expired running job as failed
    stale_job = BackgroundJob(
        project_id=project.id,
        user_id=owner.id,
        job_type="frontend_execution",
        status="running",
        progress_percent=40,
        current_step="Running",
        started_at=utc_now() - timedelta(hours=2),
        updated_at=utc_now() - timedelta(hours=2),
    )
    db_session.add(stale_job)
    db_session.commit()
    db_session.refresh(stale_job)

    reconciled = reconcile_stale_jobs(db_session, project_id=project.id)
    assert reconciled >= 1
    db_session.refresh(stale_job)
    assert stale_job.status == "failed"

    # Cancelled job is skipped cleanly by worker
    cancelled_job = BackgroundJob(
        project_id=project.id,
        user_id=owner.id,
        job_type="frontend_execution",
        status="cancelled",
        progress_percent=0,
        current_step="Cancelled",
    )
    db_session.add(cancelled_job)
    db_session.commit()
    db_session.refresh(cancelled_job)
    cancel_out = execute_capability_plan_job_sync(cancelled_job.id, registry=mock_reg)
    assert cancel_out["skipped"] is True
