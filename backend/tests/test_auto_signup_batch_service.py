import copy
import json
import threading
from datetime import timedelta

import pytest

from app.database.base import utc_now
from app.database.session import SessionLocal
from app.models.execution import TestResult, TestRun
from app.models.job import BackgroundJob
from app.models.project import Project
from app.models.reporting import EvidenceArtifact
from app.models.user import User
from app.schemas.auto_signup import (
    AutoSignupBatchApproval,
    AutoSignupExecutionResult,
    AutoSignupScenario,
    AutoSignupValidationErrorItem,
    SignupFieldSchema,
    SignupFormSchema,
    VerifiedDeliveryConfig,
)
from app.services.auto_signup_batch_service import AutoSignupBatchService
from app.services.auto_signup_executor import AutoSignupAuthorizationError, scrub_scenario_secrets
from app.services.report_generator import ReportGeneratorService
from app.workers.jobs_worker import reconcile_stale_jobs


def _sample_form() -> SignupFormSchema:
    return SignupFormSchema(
        form_id="signup-form",
        page_url="https://acme.example.test/signup",
        fields=[
            SignupFieldSchema(name="email", field_type="email", required=True, semantic_type="email"),
            SignupFieldSchema(name="password", field_type="password", required=True, semantic_type="password"),
            SignupFieldSchema(name="phone", field_type="tel", required=False, semantic_type="phone"),
        ],
    )


def _sample_scenarios() -> list[AutoSignupScenario]:
    return [
        AutoSignupScenario(
            scenario_id="SC-POS-01",
            category="positive",
            description="Valid signup",
            dataset_id="AS-POS-01",
            expected_outcome="Account created",
            outcome_classification="EXPECTED_SUCCESS",
            field_values={"email": "qa+b1@example.test", "password": "SuperSecretPassword!99"},
            sensitive_fields=["password"],
        ),
        AutoSignupScenario(
            scenario_id="SC-NEG-01",
            category="negative",
            description="Invalid email",
            dataset_id="AS-NEG-01",
            expected_outcome="Validation error",
            outcome_classification="EXPECTED_VALIDATION_ERROR",
            field_values={"email": "bad-email", "password": "SuperSecretPassword!99"},
            sensitive_fields=["password"],
        ),
    ]


def _sample_approval(
    project_id: int,
    *,
    user_id: int = 1,
    batch_id: str = "batch-001",
    env: str = "staging",
    expires_delta: timedelta = timedelta(hours=1),
    approved_scenario_ids: list[str] | None = None,
) -> AutoSignupBatchApproval:
    now = utc_now()
    return AutoSignupBatchApproval(
        batch_id=batch_id,
        project_id=project_id,
        requested_by_user_id=user_id,
        target_domain="example.test",
        authorized_tenant_subdomains=["acme"],
        approved_at=now,
        expires_at=now + expires_delta,
        approved_scenario_ids=approved_scenario_ids if approved_scenario_ids is not None else ["SC-POS-01", "SC-NEG-01"],
        environment_type=env,
    )


def test_batch_safety_rejections() -> None:
    """Covers 11, 12, 13: unauthorized target, unknown/production environment, email/SMS test-sink enforcement."""
    db = SessionLocal()
    try:
        user = db.query(User).order_by(User.id.asc()).first()
        proj = Project(
            owner_id=user.id,
            name="Batch Safety Test",
            base_url="https://acme.example.test",
            allowed_domains=["example.test"],
            environment_type="staging",
            target_verified=True,
        )
        db.add(proj)
        db.commit()
        db.refresh(proj)

        svc = AutoSignupBatchService(db)
        form = _sample_form()
        scenarios = _sample_scenarios()
        approval = _sample_approval(proj.id, user_id=user.id)

        # 11. Unauthorized target URL
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://evil.org/signup",
                form=form,
                scenarios=scenarios,
                approval=approval,
                allow_local=True,
                enqueue_fn=lambda jid: "t-unused",
            )

        # 12a. Production environment rejected
        proj_prod = Project(
            owner_id=user.id,
            name="Prod Proj",
            base_url="https://acme.example.test",
            allowed_domains=["example.test"],
            environment_type="production",
            target_verified=True,
        )
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=proj_prod,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=scenarios,
                approval=approval,
                allow_local=True,
                enqueue_fn=lambda jid: "t-unused",
            )

        # 12b. Unknown environment rejected
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=scenarios,
                approval=_sample_approval(proj.id, env="unknown_env"),
                allow_local=True,
                enqueue_fn=lambda jid: "t-unused",
            )

        # 13a. Real external email rejected when allow_real_email_sms=False
        real_email_sc = [
            AutoSignupScenario(
                scenario_id="SC-POS-01",
                category="positive",
                description="Real email blocked",
                expected_outcome="Blocked",
                field_values={"email": "real.person@gmail.com", "password": "Password!99"},
            )
        ]
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=real_email_sc,
                approval=approval,
                allow_local=True,
                enqueue_fn=lambda jid: "t-unused",
            )

        # 13b. Real phone rejected when allow_real_email_sms=False
        real_phone_sc = [
            AutoSignupScenario(
                scenario_id="SC-POS-01",
                category="positive",
                description="Real phone blocked",
                expected_outcome="Blocked",
                field_values={"email": "qa@example.test", "phone": "+14155551234" if False else "+19876543210"},
            )
        ]
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=real_phone_sc,
                approval=approval,
                allow_local=True,
                enqueue_fn=lambda jid: "t-unused",
            )
    finally:
        proj_del = db.query(Project).filter(Project.name == "Batch Safety Test").first()
        if proj_del is not None:
            db.delete(proj_del)
            db.commit()
        db.close()


def test_batch_lifecycle_progress_isolation_redaction_and_evidence() -> None:
    """Covers 1-4, 6, 9, 14, 15: queueing, idempotency, execution, progress, failure isolation, heartbeat, redaction, evidence."""
    db = SessionLocal()
    project_id = None
    try:
        user = db.query(User).order_by(User.id.asc()).first()
        proj = Project(
            owner_id=user.id,
            name="Batch Lifecycle Project",
            base_url="https://acme.example.test",
            allowed_domains=["example.test"],
            environment_type="staging",
            target_verified=True,
        )
        db.add(proj)
        db.commit()
        db.refresh(proj)
        project_id = proj.id

        svc = AutoSignupBatchService(db)
        form = _sample_form()
        scenarios = _sample_scenarios()
        approval = _sample_approval(proj.id, user_id=user.id, batch_id="batch-life-1")
        enqueued_ids: list[int] = []

        # 1. Queue batch
        job = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=form,
            scenarios=scenarios,
            approval=approval,
            allow_local=True,
            enqueue_fn=lambda jid: (enqueued_ids.append(jid) or "celery-task-1"),
        )
        assert job.job_type == "auto_signup"
        assert job.status == "queued"
        assert job.celery_task_id == "celery-task-1"
        assert len(enqueued_ids) == 1

        # 9. Duplicate submission prevented via idempotency_key
        dup_job = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=form,
            scenarios=scenarios,
            approval=approval,
            allow_local=True,
            enqueue_fn=lambda jid: (enqueued_ids.append(jid) or "celery-task-2"),
        )
        assert dup_job.id == job.id
        assert len(enqueued_ids) == 1

        # 2-4, 6, 15. Execute with mocked executor: SC-POS-01 fails/raises, SC-NEG-01 still executes & saves evidence
        progress_snapshots: list[int] = []

        class MockExecutor:
            def __init__(self, evidence_collector):
                self.evidence_collector = evidence_collector

            def execute_scenario(self, *, project, target_url, form, scenario, approval, allow_local, test_result):
                db.refresh(job)
                progress_snapshots.append(job.progress_percent)
                if scenario.scenario_id == "SC-POS-01":
                    raise RuntimeError("Simulated scenario 1 crash with secret SuperSecretPassword!99")
                art = self.evidence_collector.save_screenshot(test_result, b"\x89PNG\r\n\x1a\nfake", label="mock_neg")
                return AutoSignupExecutionResult(
                    scenario_id=scenario.scenario_id,
                    dataset_id=scenario.dataset_id,
                    execution_state="COMPLETED",
                    functional_outcome="PASSED",
                    outcome_classification="EXPECTED_VALIDATION_ERROR",
                    expected_outcome=scenario.expected_outcome,
                    actual_outcome="Validation error detected",
                    submission_attempted=True,
                    account_creation_confirmed="not_confirmed",
                    final_url=target_url,
                    evidence_references=[{"artifact_type": "screenshot", "file_path": art.file_path}],
                    started_at=utc_now(),
                    finished_at=utc_now(),
                )

        out = svc.execute_batch_job(job.id, executor_factory=MockExecutor)
        assert out["batch_status"] == "PARTIALLY_COMPLETED"
        assert out["completed_scenarios"] == 2
        assert len(progress_snapshots) == 2

        db.refresh(job)
        assert job.status == "completed"
        assert job.progress_percent == 100
        assert job.result_reference["batch_status"] == "PARTIALLY_COMPLETED"

        # 14. Sensitive data redacted in persisted job & TestResult records
        blob = json.dumps(
            {
                "req": {k: v for k, v in job.request_payload.items() if k != "encrypted_scenarios"},
                "ref": job.result_reference,
            }
        )
        assert "SuperSecretPassword!99" not in blob

        run = db.query(TestRun).filter(TestRun.id == out["run_id"]).first()
        assert run is not None and run.passed_tests == 1 and run.error_tests == 1
        results = db.query(TestResult).filter(TestResult.test_run_id == run.id).all()
        assert len(results) == 2
        artifacts = (
            db.query(EvidenceArtifact)
            .filter(EvidenceArtifact.test_result_id.in_([r.id for r in results]))
            .all()
        )
        assert len(artifacts) == 1
    finally:
        if project_id is not None:
            p = db.query(Project).filter(Project.id == project_id).first()
            if p is not None:
                db.delete(p)
                db.commit()
        db.close()


def test_delivery_prevention_and_echoed_secret_redaction_across_reports_and_evidence() -> None:
    """Covers unsafe email domains, 555/000 phone heuristic removal, verified sinks, and echoed secret redaction in DB/reports/evidence."""
    db = SessionLocal()
    project_id = None
    try:
        user = db.query(User).order_by(User.id.asc()).first()
        proj = Project(
            owner_id=user.id,
            name="Delivery & Redaction Hardening",
            base_url="https://acme.example.test",
            allowed_domains=["example.test"],
            environment_type="staging",
            target_verified=True,
        )
        db.add(proj)
        db.commit()
        db.refresh(proj)
        project_id = proj.id

        svc = AutoSignupBatchService(db)
        form = _sample_form()
        approval = _sample_approval(proj.id, user_id=user.id, batch_id="b-deliv-1", approved_scenario_ids=["SC-POS-01"])

        # 1. Unsafe external email domains rejected (including example.com and unverified approved_test_email_domains)
        ext_email_sc = [
            AutoSignupScenario(
                scenario_id="SC-POS-01",
                category="positive",
                description="External email",
                expected_outcome="Blocked",
                field_values={"email": "qa@example.com", "password": "EchoedSecretPass!88"},
            )
        ]
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=ext_email_sc,
                approval=approval,
                allow_local=True,
                approved_test_email_domains=["example.com"],
                enqueue_fn=lambda jid: "t",
            )

        # 2. 555 and 000 phone heuristics are NO LONGER accepted in non_delivery mode
        for heuristic_phone in ("+15550100199", "0001234567"):
            ph_sc = [
                AutoSignupScenario(
                    scenario_id="SC-POS-01",
                    category="positive",
                    description="Heuristic phone blocked",
                    expected_outcome="Blocked",
                    field_values={"email": "qa@example.test", "phone": heuristic_phone, "password": "EchoedSecretPass!88"},
                )
            ]
            with pytest.raises(AutoSignupAuthorizationError):
                svc.create_and_queue_batch(
                    project=proj,
                    user_id=user.id,
                    target_url="https://acme.example.test/signup",
                    form=form,
                    scenarios=ph_sc,
                    approval=approval,
                    allow_local=True,
                    enqueue_fn=lambda jid: "t",
                )

        # 3. Unverified verified_test_sink (sink_verified=False) rejected; verified_test_sink (sink_verified=True) allowed
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=ext_email_sc,
                approval=approval,
                allow_local=True,
                delivery_config=VerifiedDeliveryConfig(
                    mode="verified_test_sink",
                    verified_email_sink_domains=["example.com"],
                    sink_verified=False,
                ),
                enqueue_fn=lambda jid: "t",
            )

        verified_sc = [
            AutoSignupScenario(
                scenario_id="SC-POS-01",
                category="positive",
                description="Verified sink + echoed secret test",
                expected_outcome="Success",
                field_values={
                    "email": "qa@sink.example.com",
                    "phone": "+15550100199",
                    "password": "EchoedSecretPass!88",
                    "otp": "948271",
                },
                sensitive_fields=["password", "otp"],
            )
        ]
        job = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=form,
            scenarios=verified_sc,
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-deliv-verified", approved_scenario_ids=["SC-POS-01"]),
            allow_local=True,
            delivery_config=VerifiedDeliveryConfig(
                mode="verified_test_sink",
                verified_email_sink_domains=["sink.example.com"],
                verified_sms_sink_numbers=["+15550100199"],
                sink_verified=True,
            ),
            enqueue_fn=lambda jid: "t-ver",
        )

        # 4. Echoed secret in server error, validation message, console, network, and report output is scrubbed
        class EchoingExecutor:
            def __init__(self, evidence_collector):
                self.evidence_collector = evidence_collector

            def execute_scenario(self, *, project, target_url, form, scenario, approval, allow_local, test_result):
                art = self.evidence_collector.save_screenshot(test_result, b"\x89PNG\r\n\x1a\nfake", label="echo_test")
                raw_res = AutoSignupExecutionResult(
                    scenario_id=scenario.scenario_id,
                    dataset_id=scenario.dataset_id,
                    execution_state="COMPLETED",
                    functional_outcome="FAILED",
                    outcome_classification="EXPECTED_VALIDATION_ERROR",
                    expected_outcome=scenario.expected_outcome,
                    actual_outcome="Server echoed EchoedSecretPass!88 and OTP 948271",
                    submission_attempted=True,
                    account_creation_confirmed="not_confirmed",
                    validation_errors=[
                        AutoSignupValidationErrorItem(
                            field="password",
                            message="Rejected value EchoedSecretPass!88",
                            source="ui",
                        )
                    ],
                    console_summary={"total_events": 1, "errors": [{"message": "Console leaked EchoedSecretPass!88"}]},
                    network_summary={"captured_requests": 1, "captured_responses": 1, "network_errors": [{"message": "API echoed 948271"}]},
                    evidence_references=[{"artifact_type": "screenshot", "file_path": art.file_path, "note": "EchoedSecretPass!88"}],
                    started_at=utc_now(),
                    finished_at=utc_now(),
                    error_details="Exception echoing EchoedSecretPass!88 and 948271",
                )
                return AutoSignupExecutionResult.model_validate(scrub_scenario_secrets(raw_res.model_dump(mode="json"), scenario))

        out = svc.execute_batch_job(job.id, executor_factory=EchoingExecutor)
        db.refresh(job)

        # Verify zero leakage in BackgroundJob, TestResult, and generated ExecutionReport
        job_blob = json.dumps(
            {
                "req": {k: v for k, v in job.request_payload.items() if k != "encrypted_scenarios"},
                "ref": job.result_reference,
            }
        )
        assert "EchoedSecretPass!88" not in job_blob
        assert "948271" not in job_blob
        assert "[REDACTED]" in job_blob

        run = db.query(TestRun).filter(TestRun.id == out["run_id"]).first()
        res_row = db.query(TestResult).filter(TestResult.test_run_id == run.id).first()
        row_blob = json.dumps(
            {
                "actual": res_row.actual_result,
                "err": res_row.error_description,
                "console": res_row.console_errors,
                "net": res_row.network_errors,
                "req": res_row.redacted_request,
                "snap": res_row.response_snapshot,
            }
        )
        assert "EchoedSecretPass!88" not in row_blob
        assert "948271" not in row_blob

        report = ReportGeneratorService(db).generate_for_run(run)
        report_blob = json.dumps(
            [r.model_dump() if hasattr(r, "model_dump") else r for r in report]
            if isinstance(report, list)
            else (report.model_dump() if hasattr(report, "model_dump") else report),
            default=str,
        )
        assert "EchoedSecretPass!88" not in report_blob
        assert "948271" not in report_blob
    finally:
        if project_id is not None:
            p = db.query(Project).filter(Project.id == project_id).first()
            if p is not None:
                db.delete(p)
                db.commit()
        db.close()


def test_redelivery_counter_reconstruction_pre_submit_crash_and_enqueue_failure() -> None:
    """Covers task redelivery counter reconstruction, execution_started vs submission_attempted, and enqueue failure recovery."""
    db = SessionLocal()
    project_id = None
    try:
        user = db.query(User).order_by(User.id.asc()).first()
        proj = Project(
            owner_id=user.id,
            name="Worker Recovery Hardening",
            base_url="https://acme.example.test",
            allowed_domains=["example.test"],
            environment_type="staging",
            target_verified=True,
        )
        db.add(proj)
        db.commit()
        db.refresh(proj)
        project_id = proj.id

        svc = AutoSignupBatchService(db)
        form = _sample_form()
        scenarios = _sample_scenarios()

        # 1. Enqueue failure -> BackgroundJob and TestRun marked failed (never stuck queued)
        def _failing_enqueue(jid: int):
            raise ConnectionError("Redis broker unreachable")

        with pytest.raises(RuntimeError, match="enqueue failed"):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=scenarios,
                approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-enq-fail"),
                allow_local=True,
                enqueue_fn=_failing_enqueue,
            )
        failed_enq_job = (
            db.query(BackgroundJob)
            .filter(BackgroundJob.project_id == proj.id, BackgroundJob.job_type == "auto_signup")
            .order_by(BackgroundJob.id.desc())
            .first()
        )
        assert failed_enq_job is not None
        assert failed_enq_job.status == "failed"
        assert failed_enq_job.result_reference["dispatch_state"] == "dispatch_failed"
        failed_enq_run = db.query(TestRun).filter(TestRun.id == failed_enq_job.result_reference["run_id"]).first()
        assert failed_enq_run is not None and failed_enq_run.status == "failed"

        # 2. Undispatched queued job reconciled on stale timeout
        job_undisp = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=form,
            scenarios=scenarios,
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-undisp"),
            allow_local=True,
            enqueue_fn=lambda jid: None,
        )
        job_undisp.updated_at = utc_now() - timedelta(hours=2)
        db.commit()
        reconcile_stale_jobs(db, stale_after_s=60, project_id=proj.id)
        db.refresh(job_undisp)
        assert job_undisp.status == "failed"
        assert job_undisp.result_reference["dispatch_state"] == "dispatch_timeout"

        # 3. Redelivery after SC-POS-01 completed: never re-executed, counters reconstructed from persisted TestResults
        job_redeliv = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=form,
            scenarios=scenarios,
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-redeliv"),
            allow_local=True,
            enqueue_fn=lambda jid: "t-redeliv",
        )
        run_id = job_redeliv.result_reference["run_id"]
        pos_case_id = job_redeliv.request_payload["scenario_case_ids"]["SC-POS-01"]
        db.add(
            TestResult(
                test_run_id=run_id,
                test_case_id=pos_case_id,
                status="passed",
                actual_result="Previously completed",
            )
        )
        rref = copy.deepcopy(job_redeliv.result_reference)
        rref["scenario_checkpoints"]["SC-POS-01"] = {"state": "completed", "submission_attempted": True}
        rref["scenario_results"] = [{"scenario_id": "SC-POS-01", "functional_outcome": "PASSED"}]
        job_redeliv.result_reference = rref
        db.commit()

        redeliv_executed: list[str] = []
        observed_checkpoints: list[str] = []

        class RedeliveryExecutor:
            def __init__(self, ec):
                pass

            def execute_scenario(self, *, scenario, on_before_submit=None, **kwargs):
                redeliv_executed.append(scenario.scenario_id)
                db.refresh(job_redeliv)
                observed_checkpoints.append(job_redeliv.result_reference["scenario_checkpoints"][scenario.scenario_id]["state"])
                if on_before_submit is not None:
                    on_before_submit()
                db.refresh(job_redeliv)
                observed_checkpoints.append(job_redeliv.result_reference["scenario_checkpoints"][scenario.scenario_id]["state"])
                return AutoSignupExecutionResult(
                    scenario_id=scenario.scenario_id,
                    execution_state="COMPLETED",
                    functional_outcome="PASSED",
                    outcome_classification="EXPECTED_VALIDATION_ERROR",
                    expected_outcome=scenario.expected_outcome,
                    actual_outcome="Validated",
                    submission_attempted=True,
                    account_creation_confirmed="not_confirmed",
                    started_at=utc_now(),
                    finished_at=utc_now(),
                )

        redeliv_out = svc.execute_batch_job(job_redeliv.id, executor_factory=RedeliveryExecutor)
        assert redeliv_executed == ["SC-NEG-01"]
        assert observed_checkpoints == ["execution_started", "submission_attempted"]
        assert redeliv_out["batch_status"] == "COMPLETED"
        run_redeliv = db.query(TestRun).filter(TestRun.id == run_id).first()
        assert run_redeliv.passed_tests == 2
        assert run_redeliv.failed_tests == 0
        assert run_redeliv.error_tests == 0

        # 4. Crash during execution_started (before submit) -> execution_failed_before_submit (submission_attempted=False)
        job_pre = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=form,
            scenarios=scenarios,
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-pre-crash"),
            allow_local=True,
            enqueue_fn=lambda jid: "t-pre",
        )
        pref = copy.deepcopy(job_pre.result_reference)
        pref["scenario_checkpoints"]["SC-POS-01"] = {"state": "execution_started", "submission_attempted": False}
        job_pre.result_reference = pref
        db.commit()

        pre_executed: list[str] = []

        class PreCrashExecutor:
            def __init__(self, ec):
                pass

            def execute_scenario(self, *, scenario, **kwargs):
                pre_executed.append(scenario.scenario_id)
                return AutoSignupExecutionResult(
                    scenario_id=scenario.scenario_id,
                    execution_state="COMPLETED",
                    functional_outcome="PASSED",
                    outcome_classification="EXPECTED_VALIDATION_ERROR",
                    expected_outcome=scenario.expected_outcome,
                    actual_outcome="Validated",
                    submission_attempted=True,
                    account_creation_confirmed="not_confirmed",
                    started_at=utc_now(),
                    finished_at=utc_now(),
                )

        pre_out = svc.execute_batch_job(job_pre.id, executor_factory=PreCrashExecutor)
        assert pre_executed == ["SC-NEG-01"]
        db.refresh(job_pre)
        assert job_pre.result_reference["scenario_checkpoints"]["SC-POS-01"]["state"] == "execution_failed_before_submit"
        assert job_pre.result_reference["scenario_checkpoints"]["SC-POS-01"]["submission_attempted"] is False
        assert pre_out["batch_status"] == "PARTIALLY_COMPLETED"
    finally:
        if project_id is not None:
            p = db.query(Project).filter(Project.id == project_id).first()
            if p is not None:
                db.delete(p)
                db.commit()
        db.close()


def test_migration_downgrade_refuses_history_deletion_and_legacy_null_compatibility() -> None:
    """Verify legacy NULL/duplicate non-auto_signup idempotency keys, DB constraint presence, and safe downgrade refusal."""
    from pathlib import Path
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    db = SessionLocal()
    project_id = None
    try:
        user = db.query(User).order_by(User.id.asc()).first()
        proj = Project(
            owner_id=user.id,
            name="Migration & Legacy Compat Project",
            base_url="https://acme.example.test",
            allowed_domains=["example.test"],
            environment_type="staging",
            target_verified=True,
        )
        db.add(proj)
        db.commit()
        db.refresh(proj)
        project_id = proj.id

        # 1. Verify unique constraint exists in MySQL
        idx_count = db.execute(
            text(
                "SELECT COUNT(*) FROM information_schema.table_constraints "
                "WHERE table_schema = DATABASE() AND table_name = 'background_jobs' "
                "AND constraint_name = 'uq_background_jobs_project_auto_signup_idem'"
            )
        ).scalar()
        assert int(idx_count or 0) == 1

        # 2. Multiple legacy website_crawl jobs with NULL and duplicate idempotency_keys coexist cleanly
        j1 = BackgroundJob(project_id=proj.id, user_id=user.id, job_type="website_crawl", status="completed", idempotency_key=None)
        j2 = BackgroundJob(project_id=proj.id, user_id=user.id, job_type="website_crawl", status="completed", idempotency_key=None)
        j3 = BackgroundJob(project_id=proj.id, user_id=user.id, job_type="website_crawl", status="completed", idempotency_key="crawl-same")
        j4 = BackgroundJob(project_id=proj.id, user_id=user.id, job_type="website_crawl", status="completed", idempotency_key="crawl-same")
        db.add_all([j1, j2, j3, j4])
        db.commit()

        # 3. Create an auto_signup job record -> Alembic downgrade must REFUSE without deleting it
        svc = AutoSignupBatchService(db)
        as_job = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=_sample_form(),
            scenarios=_sample_scenarios(),
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-mig-guard"),
            allow_local=True,
            enqueue_fn=lambda jid: "t-mig",
        )

        alembic_cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        try:
            with pytest.raises(RuntimeError, match="Refusing to downgrade"):
                command.downgrade(alembic_cfg, "c3a1f8e2b910")
        finally:
            command.upgrade(alembic_cfg, "head")

        # Verify the auto_signup record was NOT silently deleted
        db.expire_all()
        still_there = db.query(BackgroundJob).filter(BackgroundJob.id == as_job.id).first()
        assert still_there is not None
    finally:
        if project_id is not None:
            p = db.query(Project).filter(Project.id == project_id).first()
            if p is not None:
                db.delete(p)
                db.commit()
        db.close()


def test_hardened_ownership_approvals_concurrency_and_uncertain_jobs() -> None:
    """Covers ownership violations, invalid approvals, canonical idempotency, concurrency, failed/cancelled/uncertain jobs."""
    db = SessionLocal()
    project_id = None
    try:
        user = db.query(User).order_by(User.id.asc()).first()
        proj = Project(
            owner_id=user.id,
            name="Batch Hardening Project",
            base_url="https://acme.example.test",
            allowed_domains=["example.test"],
            environment_type="staging",
            target_verified=True,
        )
        db.add(proj)
        db.commit()
        db.refresh(proj)
        project_id = proj.id

        svc = AutoSignupBatchService(db)
        form = _sample_form()
        scenarios = _sample_scenarios()

        # 1. Ownership violations (mismatched approval owner and mismatched project owner)
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=scenarios,
                approval=_sample_approval(proj.id, user_id=user.id + 999, batch_id="b-own-1"),
                allow_local=True,
                enqueue_fn=lambda jid: "t",
            )
        other_proj = Project(
            owner_id=user.id + 999,
            name="Other Owner Project",
            base_url="https://acme.example.test",
            allowed_domains=["example.test"],
            environment_type="staging",
            target_verified=True,
        )
        other_proj.id = proj.id
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=other_proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=scenarios,
                approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-own-2"),
                allow_local=True,
                enqueue_fn=lambda jid: "t",
            )

        # 2. Invalid approvals: empty approved_scenario_ids, duplicates, unapproved scenario
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=scenarios,
                approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-emp", approved_scenario_ids=[]),
                allow_local=True,
                enqueue_fn=lambda jid: "t",
            )
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=scenarios,
                approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-dup-a", approved_scenario_ids=["SC-POS-01", "SC-POS-01"]),
                allow_local=True,
                enqueue_fn=lambda jid: "t",
            )
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=[scenarios[0], scenarios[0]],
                approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-dup-s", approved_scenario_ids=["SC-POS-01"]),
                allow_local=True,
                enqueue_fn=lambda jid: "t",
            )
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=scenarios,
                approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-unapp", approved_scenario_ids=["SC-POS-01"]),
                allow_local=True,
                enqueue_fn=lambda jid: "t",
            )

        # 3. Canonical idempotency key ignores trailing slash & password changes (no secret leakage)
        sc_alt_pw = copy.deepcopy(scenarios)
        sc_alt_pw[0].field_values["password"] = "DifferentSecretValue!123"
        k1 = svc.compute_idempotency_key(proj.id, "https://acme.example.test/signup/", "b-key", ["SC-POS-01", "SC-NEG-01"], user_id=user.id, scenarios=scenarios)
        k2 = svc.compute_idempotency_key(proj.id, "https://acme.example.test/signup", "b-key", ["SC-NEG-01", "SC-POS-01"], user_id=user.id, scenarios=sc_alt_pw)
        assert k1 == k2

        # 4. Concurrent requests hit DB unique constraint safely and produce exactly 1 job
        conc_approval = _sample_approval(proj.id, user_id=user.id, batch_id="b-conc-1")
        barrier = threading.Barrier(2)
        results_lock = threading.Lock()
        returned_job_ids: list[int] = []
        enqueue_calls: list[int] = []

        def _worker():
            s = SessionLocal()
            try:
                p_local = s.query(Project).filter(Project.id == proj.id).first()
                barrier.wait(timeout=5)
                j = AutoSignupBatchService(s).create_and_queue_batch(
                    project=p_local,
                    user_id=user.id,
                    target_url="https://acme.example.test/signup",
                    form=form,
                    scenarios=scenarios,
                    approval=conc_approval,
                    allow_local=True,
                    enqueue_fn=lambda jid: (enqueue_calls.append(jid) or f"t-conc-{jid}"),
                )
                with results_lock:
                    returned_job_ids.append(j.id)
            finally:
                s.close()

        t1 = threading.Thread(target=_worker)
        t2 = threading.Thread(target=_worker)
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)
        assert len(returned_job_ids) == 2
        assert returned_job_ids[0] == returned_job_ids[1]

        # 5. Failed/cancelled without submission returns existing job safely; uncertain submission raises
        job_unc = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=form,
            scenarios=scenarios,
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-unc-1"),
            allow_local=True,
            enqueue_fn=lambda jid: "t-unc",
        )
        # Mark cancelled with zero submissions -> safe idempotent return
        job_unc.status = "cancelled"
        db.commit()
        same_job = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=form,
            scenarios=scenarios,
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-unc-1"),
            allow_local=True,
            enqueue_fn=lambda jid: "t-unc-2",
        )
        assert same_job.id == job_unc.id

        # Mark submission_attempted / uncertain -> automatic retry is blocked
        uref = copy.deepcopy(job_unc.result_reference)
        uref["scenario_checkpoints"]["SC-POS-01"] = {"state": "submission_attempted", "submission_attempted": True}
        job_unc.status = "failed"
        job_unc.result_reference = uref
        db.commit()
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=scenarios,
                approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-unc-1"),
                allow_local=True,
                enqueue_fn=lambda jid: "t-unc-3",
            )
    finally:
        if project_id is not None:
            p = db.query(Project).filter(Project.id == project_id).first()
            if p is not None:
                db.delete(p)
                db.commit()
        db.close()


def test_delivery_prevention_and_echoed_secret_redaction_across_reports_and_evidence() -> None:
    """Covers unsafe email domains, 555/000 phone heuristic removal, verified sinks, and echoed secret redaction in DB/reports/evidence."""
    db = SessionLocal()
    project_id = None
    try:
        user = db.query(User).order_by(User.id.asc()).first()
        proj = Project(
            owner_id=user.id,
            name="Delivery & Redaction Hardening",
            base_url="https://acme.example.test",
            allowed_domains=["example.test"],
            environment_type="staging",
            target_verified=True,
        )
        db.add(proj)
        db.commit()
        db.refresh(proj)
        project_id = proj.id

        svc = AutoSignupBatchService(db)
        form = _sample_form()
        approval = _sample_approval(proj.id, user_id=user.id, batch_id="b-deliv-1", approved_scenario_ids=["SC-POS-01"])

        # 1. Unsafe external email domains rejected (including example.com and unverified approved_test_email_domains)
        ext_email_sc = [
            AutoSignupScenario(
                scenario_id="SC-POS-01",
                category="positive",
                description="External email",
                expected_outcome="Blocked",
                field_values={"email": "qa@example.com", "password": "EchoedSecretPass!88"},
            )
        ]
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=ext_email_sc,
                approval=approval,
                allow_local=True,
                approved_test_email_domains=["example.com"],
                enqueue_fn=lambda jid: "t",
            )

        # 2. 555 and 000 phone heuristics are NO LONGER accepted in non_delivery mode
        for heuristic_phone in ("+15550100199", "0001234567"):
            ph_sc = [
                AutoSignupScenario(
                    scenario_id="SC-POS-01",
                    category="positive",
                    description="Heuristic phone blocked",
                    expected_outcome="Blocked",
                    field_values={"email": "qa@example.test", "phone": heuristic_phone, "password": "EchoedSecretPass!88"},
                )
            ]
            with pytest.raises(AutoSignupAuthorizationError):
                svc.create_and_queue_batch(
                    project=proj,
                    user_id=user.id,
                    target_url="https://acme.example.test/signup",
                    form=form,
                    scenarios=ph_sc,
                    approval=approval,
                    allow_local=True,
                    enqueue_fn=lambda jid: "t",
                )

        # 3. Unverified verified_test_sink (sink_verified=False) rejected; verified_test_sink (sink_verified=True) allowed
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=ext_email_sc,
                approval=approval,
                allow_local=True,
                delivery_config=VerifiedDeliveryConfig(
                    mode="verified_test_sink",
                    verified_email_sink_domains=["example.com"],
                    sink_verified=False,
                ),
                enqueue_fn=lambda jid: "t",
            )

        verified_sc = [
            AutoSignupScenario(
                scenario_id="SC-POS-01",
                category="positive",
                description="Verified sink + echoed secret test",
                expected_outcome="Success",
                field_values={
                    "email": "qa@sink.example.com",
                    "phone": "+15550100199",
                    "password": "EchoedSecretPass!88",
                    "otp": "948271",
                },
                sensitive_fields=["password", "otp"],
            )
        ]
        job = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=form,
            scenarios=verified_sc,
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-deliv-verified", approved_scenario_ids=["SC-POS-01"]),
            allow_local=True,
            delivery_config=VerifiedDeliveryConfig(
                mode="verified_test_sink",
                verified_email_sink_domains=["sink.example.com"],
                verified_sms_sink_numbers=["+15550100199"],
                sink_verified=True,
            ),
            enqueue_fn=lambda jid: "t-ver",
        )

        # 4. Echoed secret in server error, validation message, console, network, and report output is scrubbed
        class EchoingExecutor:
            def __init__(self, evidence_collector):
                self.evidence_collector = evidence_collector

            def execute_scenario(self, *, project, target_url, form, scenario, approval, allow_local, test_result):
                art = self.evidence_collector.save_screenshot(test_result, b"\x89PNG\r\n\x1a\nfake", label="echo_test")
                raw_res = AutoSignupExecutionResult(
                    scenario_id=scenario.scenario_id,
                    dataset_id=scenario.dataset_id,
                    execution_state="COMPLETED",
                    functional_outcome="FAILED",
                    outcome_classification="EXPECTED_VALIDATION_ERROR",
                    expected_outcome=scenario.expected_outcome,
                    actual_outcome="Server echoed EchoedSecretPass!88 and OTP 948271",
                    submission_attempted=True,
                    account_creation_confirmed="not_confirmed",
                    validation_errors=[
                        AutoSignupValidationErrorItem(
                            field="password",
                            message="Rejected value EchoedSecretPass!88",
                            source="ui",
                        )
                    ],
                    console_summary={"total_events": 1, "errors": [{"message": "Console leaked EchoedSecretPass!88"}]},
                    network_summary={"captured_requests": 1, "captured_responses": 1, "network_errors": [{"message": "API echoed 948271"}]},
                    evidence_references=[{"artifact_type": "screenshot", "file_path": art.file_path, "note": "EchoedSecretPass!88"}],
                    started_at=utc_now(),
                    finished_at=utc_now(),
                    error_details="Exception echoing EchoedSecretPass!88 and 948271",
                )
                return AutoSignupExecutionResult.model_validate(scrub_scenario_secrets(raw_res.model_dump(mode="json"), scenario))

        out = svc.execute_batch_job(job.id, executor_factory=EchoingExecutor)
        db.refresh(job)

        # Verify zero leakage in BackgroundJob, TestResult, and generated ExecutionReport
        job_blob = json.dumps(
            {
                "req": {k: v for k, v in job.request_payload.items() if k != "encrypted_scenarios"},
                "ref": job.result_reference,
            }
        )
        assert "EchoedSecretPass!88" not in job_blob
        assert "948271" not in job_blob
        assert "[REDACTED]" in job_blob

        run = db.query(TestRun).filter(TestRun.id == out["run_id"]).first()
        res_row = db.query(TestResult).filter(TestResult.test_run_id == run.id).first()
        row_blob = json.dumps(
            {
                "actual": res_row.actual_result,
                "err": res_row.error_description,
                "console": res_row.console_errors,
                "net": res_row.network_errors,
                "req": res_row.redacted_request,
                "snap": res_row.response_snapshot,
            }
        )
        assert "EchoedSecretPass!88" not in row_blob
        assert "948271" not in row_blob

        report = ReportGeneratorService(db).generate_for_run(run)
        report_blob = json.dumps(
            [r.model_dump() if hasattr(r, "model_dump") else r for r in report]
            if isinstance(report, list)
            else (report.model_dump() if hasattr(report, "model_dump") else report),
            default=str,
        )
        assert "EchoedSecretPass!88" not in report_blob
        assert "948271" not in report_blob
    finally:
        if project_id is not None:
            p = db.query(Project).filter(Project.id == project_id).first()
            if p is not None:
                db.delete(p)
                db.commit()
        db.close()


def test_redelivery_counter_reconstruction_pre_submit_crash_and_enqueue_failure() -> None:
    """Covers task redelivery counter reconstruction, execution_started vs submission_attempted, and enqueue failure recovery."""
    db = SessionLocal()
    project_id = None
    try:
        user = db.query(User).order_by(User.id.asc()).first()
        proj = Project(
            owner_id=user.id,
            name="Worker Recovery Hardening",
            base_url="https://acme.example.test",
            allowed_domains=["example.test"],
            environment_type="staging",
            target_verified=True,
        )
        db.add(proj)
        db.commit()
        db.refresh(proj)
        project_id = proj.id

        svc = AutoSignupBatchService(db)
        form = _sample_form()
        scenarios = _sample_scenarios()

        # 1. Enqueue failure -> BackgroundJob and TestRun marked failed (never stuck queued)
        def _failing_enqueue(jid: int):
            raise ConnectionError("Redis broker unreachable")

        with pytest.raises(RuntimeError, match="enqueue failed"):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=scenarios,
                approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-enq-fail"),
                allow_local=True,
                enqueue_fn=_failing_enqueue,
            )
        failed_enq_job = (
            db.query(BackgroundJob)
            .filter(BackgroundJob.project_id == proj.id, BackgroundJob.job_type == "auto_signup")
            .order_by(BackgroundJob.id.desc())
            .first()
        )
        assert failed_enq_job is not None
        assert failed_enq_job.status == "failed"
        assert failed_enq_job.result_reference["dispatch_state"] == "dispatch_failed"
        failed_enq_run = db.query(TestRun).filter(TestRun.id == failed_enq_job.result_reference["run_id"]).first()
        assert failed_enq_run is not None and failed_enq_run.status == "failed"

        # 2. Undispatched queued job reconciled on stale timeout
        job_undisp = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=form,
            scenarios=scenarios,
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-undisp"),
            allow_local=True,
            enqueue_fn=lambda jid: None,
        )
        job_undisp.updated_at = utc_now() - timedelta(hours=2)
        db.commit()
        reconcile_stale_jobs(db, stale_after_s=60, project_id=proj.id)
        db.refresh(job_undisp)
        assert job_undisp.status == "failed"
        assert job_undisp.result_reference["dispatch_state"] == "dispatch_timeout"

        # 3. Redelivery after SC-POS-01 completed: never re-executed, counters reconstructed from persisted TestResults
        job_redeliv = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=form,
            scenarios=scenarios,
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-redeliv"),
            allow_local=True,
            enqueue_fn=lambda jid: "t-redeliv",
        )
        run_id = job_redeliv.result_reference["run_id"]
        pos_case_id = job_redeliv.request_payload["scenario_case_ids"]["SC-POS-01"]
        db.add(
            TestResult(
                test_run_id=run_id,
                test_case_id=pos_case_id,
                status="passed",
                actual_result="Previously completed",
            )
        )
        rref = copy.deepcopy(job_redeliv.result_reference)
        rref["scenario_checkpoints"]["SC-POS-01"] = {"state": "completed", "submission_attempted": True}
        rref["scenario_results"] = [{"scenario_id": "SC-POS-01", "functional_outcome": "PASSED"}]
        job_redeliv.result_reference = rref
        db.commit()

        redeliv_executed: list[str] = []
        observed_checkpoints: list[str] = []

        class RedeliveryExecutor:
            def __init__(self, ec):
                pass

            def execute_scenario(self, *, scenario, on_before_submit=None, **kwargs):
                redeliv_executed.append(scenario.scenario_id)
                db.refresh(job_redeliv)
                observed_checkpoints.append(job_redeliv.result_reference["scenario_checkpoints"][scenario.scenario_id]["state"])
                if on_before_submit is not None:
                    on_before_submit()
                db.refresh(job_redeliv)
                observed_checkpoints.append(job_redeliv.result_reference["scenario_checkpoints"][scenario.scenario_id]["state"])
                return AutoSignupExecutionResult(
                    scenario_id=scenario.scenario_id,
                    execution_state="COMPLETED",
                    functional_outcome="PASSED",
                    outcome_classification="EXPECTED_VALIDATION_ERROR",
                    expected_outcome=scenario.expected_outcome,
                    actual_outcome="Validated",
                    submission_attempted=True,
                    account_creation_confirmed="not_confirmed",
                    started_at=utc_now(),
                    finished_at=utc_now(),
                )

        redeliv_out = svc.execute_batch_job(job_redeliv.id, executor_factory=RedeliveryExecutor)
        assert redeliv_executed == ["SC-NEG-01"]
        assert observed_checkpoints == ["execution_started", "submission_attempted"]
        assert redeliv_out["batch_status"] == "COMPLETED"
        run_redeliv = db.query(TestRun).filter(TestRun.id == run_id).first()
        assert run_redeliv.passed_tests == 2
        assert run_redeliv.failed_tests == 0
        assert run_redeliv.error_tests == 0

        # 4. Crash during execution_started (before submit) -> execution_failed_before_submit (submission_attempted=False)
        job_pre = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=form,
            scenarios=scenarios,
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-pre-crash"),
            allow_local=True,
            enqueue_fn=lambda jid: "t-pre",
        )
        pref = copy.deepcopy(job_pre.result_reference)
        pref["scenario_checkpoints"]["SC-POS-01"] = {"state": "execution_started", "submission_attempted": False}
        job_pre.result_reference = pref
        db.commit()

        pre_executed: list[str] = []

        class PreCrashExecutor:
            def __init__(self, ec):
                pass

            def execute_scenario(self, *, scenario, **kwargs):
                pre_executed.append(scenario.scenario_id)
                return AutoSignupExecutionResult(
                    scenario_id=scenario.scenario_id,
                    execution_state="COMPLETED",
                    functional_outcome="PASSED",
                    outcome_classification="EXPECTED_VALIDATION_ERROR",
                    expected_outcome=scenario.expected_outcome,
                    actual_outcome="Validated",
                    submission_attempted=True,
                    account_creation_confirmed="not_confirmed",
                    started_at=utc_now(),
                    finished_at=utc_now(),
                )

        pre_out = svc.execute_batch_job(job_pre.id, executor_factory=PreCrashExecutor)
        assert pre_executed == ["SC-NEG-01"]
        db.refresh(job_pre)
        assert job_pre.result_reference["scenario_checkpoints"]["SC-POS-01"]["state"] == "execution_failed_before_submit"
        assert job_pre.result_reference["scenario_checkpoints"]["SC-POS-01"]["submission_attempted"] is False
        assert pre_out["batch_status"] == "PARTIALLY_COMPLETED"
    finally:
        if project_id is not None:
            p = db.query(Project).filter(Project.id == project_id).first()
            if p is not None:
                db.delete(p)
                db.commit()
        db.close()


def test_migration_downgrade_refuses_history_deletion_and_legacy_null_compatibility() -> None:
    """Verify legacy NULL/duplicate non-auto_signup idempotency keys, DB constraint presence, and safe downgrade refusal."""
    from pathlib import Path
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    db = SessionLocal()
    project_id = None
    try:
        user = db.query(User).order_by(User.id.asc()).first()
        proj = Project(
            owner_id=user.id,
            name="Migration & Legacy Compat Project",
            base_url="https://acme.example.test",
            allowed_domains=["example.test"],
            environment_type="staging",
            target_verified=True,
        )
        db.add(proj)
        db.commit()
        db.refresh(proj)
        project_id = proj.id

        # 1. Verify unique constraint exists in MySQL
        idx_count = db.execute(
            text(
                "SELECT COUNT(*) FROM information_schema.table_constraints "
                "WHERE table_schema = DATABASE() AND table_name = 'background_jobs' "
                "AND constraint_name = 'uq_background_jobs_project_auto_signup_idem'"
            )
        ).scalar()
        assert int(idx_count or 0) == 1

        # 2. Multiple legacy website_crawl jobs with NULL and duplicate idempotency_keys coexist cleanly
        j1 = BackgroundJob(project_id=proj.id, user_id=user.id, job_type="website_crawl", status="completed", idempotency_key=None)
        j2 = BackgroundJob(project_id=proj.id, user_id=user.id, job_type="website_crawl", status="completed", idempotency_key=None)
        j3 = BackgroundJob(project_id=proj.id, user_id=user.id, job_type="website_crawl", status="completed", idempotency_key="crawl-same")
        j4 = BackgroundJob(project_id=proj.id, user_id=user.id, job_type="website_crawl", status="completed", idempotency_key="crawl-same")
        db.add_all([j1, j2, j3, j4])
        db.commit()

        # 3. Create an auto_signup job record -> Alembic downgrade must REFUSE without deleting it
        svc = AutoSignupBatchService(db)
        as_job = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=_sample_form(),
            scenarios=_sample_scenarios(),
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-mig-guard"),
            allow_local=True,
            enqueue_fn=lambda jid: "t-mig",
        )

        alembic_cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        try:
            with pytest.raises(RuntimeError, match="Refusing to downgrade"):
                command.downgrade(alembic_cfg, "c3a1f8e2b910")
        finally:
            command.upgrade(alembic_cfg, "head")

        # Verify the auto_signup record was NOT silently deleted
        db.expire_all()
        still_there = db.query(BackgroundJob).filter(BackgroundJob.id == as_job.id).first()
        assert still_there is not None
    finally:
        if project_id is not None:
            p = db.query(Project).filter(Project.id == project_id).first()
            if p is not None:
                db.delete(p)
                db.commit()
        db.close()


def test_batch_cancellation_crash_recovery_stale_and_expired_approval() -> None:
    """Covers 5, 7, 8, 10: cancellation between scenarios, stale-job reconciliation, crash recovery without resubmission, expired approval."""
    db = SessionLocal()
    project_id = None
    try:
        user = db.query(User).order_by(User.id.asc()).first()
        proj = Project(
            owner_id=user.id,
            name="Batch Recovery Project",
            base_url="https://acme.example.test",
            allowed_domains=["example.test"],
            environment_type="staging",
            target_verified=True,
        )
        db.add(proj)
        db.commit()
        db.refresh(proj)
        project_id = proj.id

        svc = AutoSignupBatchService(db)
        form = _sample_form()
        scenarios = _sample_scenarios()

        # 5. Cancellation between scenarios: cancel job during scenario 1 -> scenario 2 is skipped
        job_cancel = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=form,
            scenarios=scenarios,
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="batch-cancel"),
            allow_local=True,
            enqueue_fn=lambda jid: "t-cancel",
        )
        executed_ids: list[str] = []

        class CancellingExecutor:
            def __init__(self, ec):
                pass

            def execute_scenario(self, *, scenario, **kwargs):
                executed_ids.append(scenario.scenario_id)
                # Simulate user cancelling job while scenario 1 runs
                d2 = SessionLocal()
                try:
                    j = d2.query(BackgroundJob).filter(BackgroundJob.id == job_cancel.id).first()
                    j.status = "cancelled"
                    d2.commit()
                finally:
                    d2.close()
                return AutoSignupExecutionResult(
                    scenario_id=scenario.scenario_id,
                    execution_state="COMPLETED",
                    functional_outcome="PASSED",
                    outcome_classification="EXPECTED_SUCCESS",
                    expected_outcome=scenario.expected_outcome,
                    actual_outcome="Done",
                    submission_attempted=True,
                    account_creation_confirmed="confirmed",
                    started_at=utc_now(),
                    finished_at=utc_now(),
                )

        cancel_out = svc.execute_batch_job(job_cancel.id, executor_factory=CancellingExecutor)
        assert executed_ids == ["SC-POS-01"]
        assert cancel_out["batch_status"] == "CANCELLED"

        # 8. Worker crash after submission -> checkpoint is submission_attempted -> recovery marks INCONCLUSIVE & never resubmits
        job_crash = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=form,
            scenarios=scenarios,
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="batch-crash"),
            allow_local=True,
            enqueue_fn=lambda jid: "t-crash",
        )
        ref = copy.deepcopy(job_crash.result_reference)
        ref["scenario_checkpoints"]["SC-POS-01"] = {"state": "submission_attempted", "submission_attempted": True}
        job_crash.result_reference = ref
        db.commit()

        resubmitted_ids: list[str] = []

        class NoResubmitExecutor:
            def __init__(self, ec):
                pass

            def execute_scenario(self, *, scenario, **kwargs):
                resubmitted_ids.append(scenario.scenario_id)
                return AutoSignupExecutionResult(
                    scenario_id=scenario.scenario_id,
                    execution_state="COMPLETED",
                    functional_outcome="PASSED",
                    outcome_classification="EXPECTED_VALIDATION_ERROR",
                    expected_outcome=scenario.expected_outcome,
                    actual_outcome="Validated",
                    submission_attempted=True,
                    account_creation_confirmed="not_confirmed",
                    started_at=utc_now(),
                    finished_at=utc_now(),
                )

        crash_out = svc.execute_batch_job(job_crash.id, executor_factory=NoResubmitExecutor)
        assert "SC-POS-01" not in resubmitted_ids
        assert resubmitted_ids == ["SC-NEG-01"]
        db.refresh(job_crash)
        assert job_crash.result_reference["scenario_checkpoints"]["SC-POS-01"]["state"] == "inconclusive_crash_recovery"
        assert crash_out["batch_status"] == "PARTIALLY_COMPLETED"

        # 7. Stale-job reconciliation marks running stale auto_signup job failed & marks submission_attempted inconclusive
        job_stale = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=form,
            scenarios=scenarios,
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="batch-stale"),
            allow_local=True,
            enqueue_fn=lambda jid: "t-stale",
        )
        job_stale.status = "running"
        sref = copy.deepcopy(job_stale.result_reference)
        sref["scenario_checkpoints"]["SC-POS-01"] = {"state": "submission_attempted", "submission_attempted": True}
        job_stale.result_reference = sref
        job_stale.updated_at = utc_now() - timedelta(hours=2)
        db.commit()

        reconciled = reconcile_stale_jobs(db, stale_after_s=60, project_id=proj.id)
        assert reconciled >= 1
        db.refresh(job_stale)
        assert job_stale.status == "failed"
        assert job_stale.result_reference["scenario_checkpoints"]["SC-POS-01"]["state"] == "inconclusive_crash_recovery"

        # 10. Approval expiration before execution -> rejected before submission
        job_exp = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=form,
            scenarios=[scenarios[0]],
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="batch-exp", expires_delta=timedelta(seconds=30)),
            allow_local=True,
            enqueue_fn=lambda jid: "t-exp",
        )
        # Mutate stored approval expires_at to the past before worker runs
        req_p = copy.deepcopy(job_exp.request_payload)
        req_p["approval"]["expires_at"] = (utc_now() - timedelta(minutes=5)).isoformat()
        job_exp.request_payload = req_p
        db.commit()

        exp_calls: list[str] = []

        class ShouldNotRunExecutor:
            def __init__(self, ec):
                pass

            def execute_scenario(self, *, scenario, **kwargs):
                exp_calls.append(scenario.scenario_id)
                raise AssertionError("Should not execute with expired approval")

        exp_out = svc.execute_batch_job(job_exp.id, executor_factory=ShouldNotRunExecutor)
        assert exp_calls == []
        assert exp_out["batch_status"] == "FAILED"
    finally:
        if project_id is not None:
            p = db.query(Project).filter(Project.id == project_id).first()
            if p is not None:
                db.delete(p)
                db.commit()
        db.close()


def test_delivery_prevention_and_echoed_secret_redaction_across_reports_and_evidence() -> None:
    """Covers unsafe email domains, 555/000 phone heuristic removal, verified sinks, and echoed secret redaction in DB/reports/evidence."""
    db = SessionLocal()
    project_id = None
    try:
        user = db.query(User).order_by(User.id.asc()).first()
        proj = Project(
            owner_id=user.id,
            name="Delivery & Redaction Hardening",
            base_url="https://acme.example.test",
            allowed_domains=["example.test"],
            environment_type="staging",
            target_verified=True,
        )
        db.add(proj)
        db.commit()
        db.refresh(proj)
        project_id = proj.id

        svc = AutoSignupBatchService(db)
        form = _sample_form()
        approval = _sample_approval(proj.id, user_id=user.id, batch_id="b-deliv-1", approved_scenario_ids=["SC-POS-01"])

        # 1. Unsafe external email domains rejected (including example.com and unverified approved_test_email_domains)
        ext_email_sc = [
            AutoSignupScenario(
                scenario_id="SC-POS-01",
                category="positive",
                description="External email",
                expected_outcome="Blocked",
                field_values={"email": "qa@example.com", "password": "EchoedSecretPass!88"},
            )
        ]
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=ext_email_sc,
                approval=approval,
                allow_local=True,
                approved_test_email_domains=["example.com"],
                enqueue_fn=lambda jid: "t",
            )

        # 2. 555 and 000 phone heuristics are NO LONGER accepted in non_delivery mode
        for heuristic_phone in ("+15550100199", "0001234567"):
            ph_sc = [
                AutoSignupScenario(
                    scenario_id="SC-POS-01",
                    category="positive",
                    description="Heuristic phone blocked",
                    expected_outcome="Blocked",
                    field_values={"email": "qa@example.test", "phone": heuristic_phone, "password": "EchoedSecretPass!88"},
                )
            ]
            with pytest.raises(AutoSignupAuthorizationError):
                svc.create_and_queue_batch(
                    project=proj,
                    user_id=user.id,
                    target_url="https://acme.example.test/signup",
                    form=form,
                    scenarios=ph_sc,
                    approval=approval,
                    allow_local=True,
                    enqueue_fn=lambda jid: "t",
                )

        # 3. Unverified verified_test_sink (sink_verified=False) rejected; verified_test_sink (sink_verified=True) allowed
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=ext_email_sc,
                approval=approval,
                allow_local=True,
                delivery_config=VerifiedDeliveryConfig(
                    mode="verified_test_sink",
                    verified_email_sink_domains=["example.com"],
                    sink_verified=False,
                ),
                enqueue_fn=lambda jid: "t",
            )

        verified_sc = [
            AutoSignupScenario(
                scenario_id="SC-POS-01",
                category="positive",
                description="Verified sink + echoed secret test",
                expected_outcome="Success",
                field_values={
                    "email": "qa@sink.example.com",
                    "phone": "+15550100199",
                    "password": "EchoedSecretPass!88",
                    "otp": "948271",
                },
                sensitive_fields=["password", "otp"],
            )
        ]
        job = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=form,
            scenarios=verified_sc,
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-deliv-verified", approved_scenario_ids=["SC-POS-01"]),
            allow_local=True,
            delivery_config=VerifiedDeliveryConfig(
                mode="verified_test_sink",
                verified_email_sink_domains=["sink.example.com"],
                verified_sms_sink_numbers=["+15550100199"],
                sink_verified=True,
            ),
            enqueue_fn=lambda jid: "t-ver",
        )

        # 4. Echoed secret in server error, validation message, console, network, and report output is scrubbed
        class EchoingExecutor:
            def __init__(self, evidence_collector):
                self.evidence_collector = evidence_collector

            def execute_scenario(self, *, project, target_url, form, scenario, approval, allow_local, test_result):
                art = self.evidence_collector.save_screenshot(test_result, b"\x89PNG\r\n\x1a\nfake", label="echo_test")
                raw_res = AutoSignupExecutionResult(
                    scenario_id=scenario.scenario_id,
                    dataset_id=scenario.dataset_id,
                    execution_state="COMPLETED",
                    functional_outcome="FAILED",
                    outcome_classification="EXPECTED_VALIDATION_ERROR",
                    expected_outcome=scenario.expected_outcome,
                    actual_outcome="Server echoed EchoedSecretPass!88 and OTP 948271",
                    submission_attempted=True,
                    account_creation_confirmed="not_confirmed",
                    validation_errors=[
                        AutoSignupValidationErrorItem(
                            field="password",
                            message="Rejected value EchoedSecretPass!88",
                            source="ui",
                        )
                    ],
                    console_summary={"total_events": 1, "errors": [{"message": "Console leaked EchoedSecretPass!88"}]},
                    network_summary={"captured_requests": 1, "captured_responses": 1, "network_errors": [{"message": "API echoed 948271"}]},
                    evidence_references=[{"artifact_type": "screenshot", "file_path": art.file_path, "note": "EchoedSecretPass!88"}],
                    started_at=utc_now(),
                    finished_at=utc_now(),
                    error_details="Exception echoing EchoedSecretPass!88 and 948271",
                )
                return AutoSignupExecutionResult.model_validate(scrub_scenario_secrets(raw_res.model_dump(mode="json"), scenario))

        out = svc.execute_batch_job(job.id, executor_factory=EchoingExecutor)
        db.refresh(job)

        # Verify zero leakage in BackgroundJob, TestResult, and generated ExecutionReport
        job_blob = json.dumps(
            {
                "req": {k: v for k, v in job.request_payload.items() if k != "encrypted_scenarios"},
                "ref": job.result_reference,
            }
        )
        assert "EchoedSecretPass!88" not in job_blob
        assert "948271" not in job_blob
        assert "[REDACTED]" in job_blob

        run = db.query(TestRun).filter(TestRun.id == out["run_id"]).first()
        res_row = db.query(TestResult).filter(TestResult.test_run_id == run.id).first()
        row_blob = json.dumps(
            {
                "actual": res_row.actual_result,
                "err": res_row.error_description,
                "console": res_row.console_errors,
                "net": res_row.network_errors,
                "req": res_row.redacted_request,
                "snap": res_row.response_snapshot,
            }
        )
        assert "EchoedSecretPass!88" not in row_blob
        assert "948271" not in row_blob

        report = ReportGeneratorService(db).generate_for_run(run)
        report_blob = json.dumps(
            [r.model_dump() if hasattr(r, "model_dump") else r for r in report]
            if isinstance(report, list)
            else (report.model_dump() if hasattr(report, "model_dump") else report),
            default=str,
        )
        assert "EchoedSecretPass!88" not in report_blob
        assert "948271" not in report_blob
    finally:
        if project_id is not None:
            p = db.query(Project).filter(Project.id == project_id).first()
            if p is not None:
                db.delete(p)
                db.commit()
        db.close()


def test_redelivery_counter_reconstruction_pre_submit_crash_and_enqueue_failure() -> None:
    """Covers task redelivery counter reconstruction, execution_started vs submission_attempted, and enqueue failure recovery."""
    db = SessionLocal()
    project_id = None
    try:
        user = db.query(User).order_by(User.id.asc()).first()
        proj = Project(
            owner_id=user.id,
            name="Worker Recovery Hardening",
            base_url="https://acme.example.test",
            allowed_domains=["example.test"],
            environment_type="staging",
            target_verified=True,
        )
        db.add(proj)
        db.commit()
        db.refresh(proj)
        project_id = proj.id

        svc = AutoSignupBatchService(db)
        form = _sample_form()
        scenarios = _sample_scenarios()

        # 1. Enqueue failure -> BackgroundJob and TestRun marked failed (never stuck queued)
        def _failing_enqueue(jid: int):
            raise ConnectionError("Redis broker unreachable")

        with pytest.raises(RuntimeError, match="enqueue failed"):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=scenarios,
                approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-enq-fail"),
                allow_local=True,
                enqueue_fn=_failing_enqueue,
            )
        failed_enq_job = (
            db.query(BackgroundJob)
            .filter(BackgroundJob.project_id == proj.id, BackgroundJob.job_type == "auto_signup")
            .order_by(BackgroundJob.id.desc())
            .first()
        )
        assert failed_enq_job is not None
        assert failed_enq_job.status == "failed"
        assert failed_enq_job.result_reference["dispatch_state"] == "dispatch_failed"
        failed_enq_run = db.query(TestRun).filter(TestRun.id == failed_enq_job.result_reference["run_id"]).first()
        assert failed_enq_run is not None and failed_enq_run.status == "failed"

        # 2. Undispatched queued job reconciled on stale timeout
        job_undisp = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=form,
            scenarios=scenarios,
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-undisp"),
            allow_local=True,
            enqueue_fn=lambda jid: None,
        )
        job_undisp.updated_at = utc_now() - timedelta(hours=2)
        db.commit()
        reconcile_stale_jobs(db, stale_after_s=60, project_id=proj.id)
        db.refresh(job_undisp)
        assert job_undisp.status == "failed"
        assert job_undisp.result_reference["dispatch_state"] == "dispatch_timeout"

        # 3. Redelivery after SC-POS-01 completed: never re-executed, counters reconstructed from persisted TestResults
        job_redeliv = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=form,
            scenarios=scenarios,
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-redeliv"),
            allow_local=True,
            enqueue_fn=lambda jid: "t-redeliv",
        )
        run_id = job_redeliv.result_reference["run_id"]
        pos_case_id = job_redeliv.request_payload["scenario_case_ids"]["SC-POS-01"]
        db.add(
            TestResult(
                test_run_id=run_id,
                test_case_id=pos_case_id,
                status="passed",
                actual_result="Previously completed",
            )
        )
        rref = copy.deepcopy(job_redeliv.result_reference)
        rref["scenario_checkpoints"]["SC-POS-01"] = {"state": "completed", "submission_attempted": True}
        rref["scenario_results"] = [{"scenario_id": "SC-POS-01", "functional_outcome": "PASSED"}]
        job_redeliv.result_reference = rref
        db.commit()

        redeliv_executed: list[str] = []
        observed_checkpoints: list[str] = []

        class RedeliveryExecutor:
            def __init__(self, ec):
                pass

            def execute_scenario(self, *, scenario, on_before_submit=None, **kwargs):
                redeliv_executed.append(scenario.scenario_id)
                db.refresh(job_redeliv)
                observed_checkpoints.append(job_redeliv.result_reference["scenario_checkpoints"][scenario.scenario_id]["state"])
                if on_before_submit is not None:
                    on_before_submit()
                db.refresh(job_redeliv)
                observed_checkpoints.append(job_redeliv.result_reference["scenario_checkpoints"][scenario.scenario_id]["state"])
                return AutoSignupExecutionResult(
                    scenario_id=scenario.scenario_id,
                    execution_state="COMPLETED",
                    functional_outcome="PASSED",
                    outcome_classification="EXPECTED_VALIDATION_ERROR",
                    expected_outcome=scenario.expected_outcome,
                    actual_outcome="Validated",
                    submission_attempted=True,
                    account_creation_confirmed="not_confirmed",
                    started_at=utc_now(),
                    finished_at=utc_now(),
                )

        redeliv_out = svc.execute_batch_job(job_redeliv.id, executor_factory=RedeliveryExecutor)
        assert redeliv_executed == ["SC-NEG-01"]
        assert observed_checkpoints == ["execution_started", "submission_attempted"]
        assert redeliv_out["batch_status"] == "COMPLETED"
        run_redeliv = db.query(TestRun).filter(TestRun.id == run_id).first()
        assert run_redeliv.passed_tests == 2
        assert run_redeliv.failed_tests == 0
        assert run_redeliv.error_tests == 0

        # 4. Crash during execution_started (before submit) -> execution_failed_before_submit (submission_attempted=False)
        job_pre = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=form,
            scenarios=scenarios,
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-pre-crash"),
            allow_local=True,
            enqueue_fn=lambda jid: "t-pre",
        )
        pref = copy.deepcopy(job_pre.result_reference)
        pref["scenario_checkpoints"]["SC-POS-01"] = {"state": "execution_started", "submission_attempted": False}
        job_pre.result_reference = pref
        db.commit()

        pre_executed: list[str] = []

        class PreCrashExecutor:
            def __init__(self, ec):
                pass

            def execute_scenario(self, *, scenario, **kwargs):
                pre_executed.append(scenario.scenario_id)
                return AutoSignupExecutionResult(
                    scenario_id=scenario.scenario_id,
                    execution_state="COMPLETED",
                    functional_outcome="PASSED",
                    outcome_classification="EXPECTED_VALIDATION_ERROR",
                    expected_outcome=scenario.expected_outcome,
                    actual_outcome="Validated",
                    submission_attempted=True,
                    account_creation_confirmed="not_confirmed",
                    started_at=utc_now(),
                    finished_at=utc_now(),
                )

        pre_out = svc.execute_batch_job(job_pre.id, executor_factory=PreCrashExecutor)
        assert pre_executed == ["SC-NEG-01"]
        db.refresh(job_pre)
        assert job_pre.result_reference["scenario_checkpoints"]["SC-POS-01"]["state"] == "execution_failed_before_submit"
        assert job_pre.result_reference["scenario_checkpoints"]["SC-POS-01"]["submission_attempted"] is False
        assert pre_out["batch_status"] == "PARTIALLY_COMPLETED"
    finally:
        if project_id is not None:
            p = db.query(Project).filter(Project.id == project_id).first()
            if p is not None:
                db.delete(p)
                db.commit()
        db.close()


def test_migration_downgrade_refuses_history_deletion_and_legacy_null_compatibility() -> None:
    """Verify legacy NULL/duplicate non-auto_signup idempotency keys, DB constraint presence, and safe downgrade refusal."""
    from pathlib import Path
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    db = SessionLocal()
    project_id = None
    try:
        user = db.query(User).order_by(User.id.asc()).first()
        proj = Project(
            owner_id=user.id,
            name="Migration & Legacy Compat Project",
            base_url="https://acme.example.test",
            allowed_domains=["example.test"],
            environment_type="staging",
            target_verified=True,
        )
        db.add(proj)
        db.commit()
        db.refresh(proj)
        project_id = proj.id

        # 1. Verify unique constraint exists in MySQL
        idx_count = db.execute(
            text(
                "SELECT COUNT(*) FROM information_schema.table_constraints "
                "WHERE table_schema = DATABASE() AND table_name = 'background_jobs' "
                "AND constraint_name = 'uq_background_jobs_project_auto_signup_idem'"
            )
        ).scalar()
        assert int(idx_count or 0) == 1

        # 2. Multiple legacy website_crawl jobs with NULL and duplicate idempotency_keys coexist cleanly
        j1 = BackgroundJob(project_id=proj.id, user_id=user.id, job_type="website_crawl", status="completed", idempotency_key=None)
        j2 = BackgroundJob(project_id=proj.id, user_id=user.id, job_type="website_crawl", status="completed", idempotency_key=None)
        j3 = BackgroundJob(project_id=proj.id, user_id=user.id, job_type="website_crawl", status="completed", idempotency_key="crawl-same")
        j4 = BackgroundJob(project_id=proj.id, user_id=user.id, job_type="website_crawl", status="completed", idempotency_key="crawl-same")
        db.add_all([j1, j2, j3, j4])
        db.commit()

        # 3. Create an auto_signup job record -> Alembic downgrade must REFUSE without deleting it
        svc = AutoSignupBatchService(db)
        as_job = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=_sample_form(),
            scenarios=_sample_scenarios(),
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-mig-guard"),
            allow_local=True,
            enqueue_fn=lambda jid: "t-mig",
        )

        alembic_cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        try:
            with pytest.raises(RuntimeError, match="Refusing to downgrade"):
                command.downgrade(alembic_cfg, "c3a1f8e2b910")
        finally:
            command.upgrade(alembic_cfg, "head")

        # Verify the auto_signup record was NOT silently deleted
        db.expire_all()
        still_there = db.query(BackgroundJob).filter(BackgroundJob.id == as_job.id).first()
        assert still_there is not None
    finally:
        if project_id is not None:
            p = db.query(Project).filter(Project.id == project_id).first()
            if p is not None:
                db.delete(p)
                db.commit()
        db.close()


def test_hardened_ownership_approvals_concurrency_and_uncertain_jobs() -> None:
    """Covers ownership violations, invalid approvals, canonical idempotency, concurrency, failed/cancelled/uncertain jobs."""
    db = SessionLocal()
    project_id = None
    try:
        user = db.query(User).order_by(User.id.asc()).first()
        proj = Project(
            owner_id=user.id,
            name="Batch Hardening Project",
            base_url="https://acme.example.test",
            allowed_domains=["example.test"],
            environment_type="staging",
            target_verified=True,
        )
        db.add(proj)
        db.commit()
        db.refresh(proj)
        project_id = proj.id

        svc = AutoSignupBatchService(db)
        form = _sample_form()
        scenarios = _sample_scenarios()

        # 1. Ownership violations (mismatched approval owner and mismatched project owner)
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=scenarios,
                approval=_sample_approval(proj.id, user_id=user.id + 999, batch_id="b-own-1"),
                allow_local=True,
                enqueue_fn=lambda jid: "t",
            )
        other_proj = Project(
            owner_id=user.id + 999,
            name="Other Owner Project",
            base_url="https://acme.example.test",
            allowed_domains=["example.test"],
            environment_type="staging",
            target_verified=True,
        )
        other_proj.id = proj.id
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=other_proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=scenarios,
                approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-own-2"),
                allow_local=True,
                enqueue_fn=lambda jid: "t",
            )

        # 2. Invalid approvals: empty approved_scenario_ids, duplicates, unapproved scenario
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=scenarios,
                approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-emp", approved_scenario_ids=[]),
                allow_local=True,
                enqueue_fn=lambda jid: "t",
            )
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=scenarios,
                approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-dup-a", approved_scenario_ids=["SC-POS-01", "SC-POS-01"]),
                allow_local=True,
                enqueue_fn=lambda jid: "t",
            )
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=[scenarios[0], scenarios[0]],
                approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-dup-s", approved_scenario_ids=["SC-POS-01"]),
                allow_local=True,
                enqueue_fn=lambda jid: "t",
            )
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=scenarios,
                approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-unapp", approved_scenario_ids=["SC-POS-01"]),
                allow_local=True,
                enqueue_fn=lambda jid: "t",
            )

        # 3. Canonical idempotency key ignores trailing slash & password changes (no secret leakage)
        sc_alt_pw = copy.deepcopy(scenarios)
        sc_alt_pw[0].field_values["password"] = "DifferentSecretValue!123"
        k1 = svc.compute_idempotency_key(proj.id, "https://acme.example.test/signup/", "b-key", ["SC-POS-01", "SC-NEG-01"], user_id=user.id, scenarios=scenarios)
        k2 = svc.compute_idempotency_key(proj.id, "https://acme.example.test/signup", "b-key", ["SC-NEG-01", "SC-POS-01"], user_id=user.id, scenarios=sc_alt_pw)
        assert k1 == k2

        # 4. Concurrent requests hit DB unique constraint safely and produce exactly 1 job
        conc_approval = _sample_approval(proj.id, user_id=user.id, batch_id="b-conc-1")
        barrier = threading.Barrier(2)
        results_lock = threading.Lock()
        returned_job_ids: list[int] = []
        enqueue_calls: list[int] = []

        def _worker():
            s = SessionLocal()
            try:
                p_local = s.query(Project).filter(Project.id == proj.id).first()
                barrier.wait(timeout=5)
                j = AutoSignupBatchService(s).create_and_queue_batch(
                    project=p_local,
                    user_id=user.id,
                    target_url="https://acme.example.test/signup",
                    form=form,
                    scenarios=scenarios,
                    approval=conc_approval,
                    allow_local=True,
                    enqueue_fn=lambda jid: (enqueue_calls.append(jid) or f"t-conc-{jid}"),
                )
                with results_lock:
                    returned_job_ids.append(j.id)
            finally:
                s.close()

        t1 = threading.Thread(target=_worker)
        t2 = threading.Thread(target=_worker)
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)
        assert len(returned_job_ids) == 2
        assert returned_job_ids[0] == returned_job_ids[1]

        # 5. Failed/cancelled without submission returns existing job safely; uncertain submission raises
        job_unc = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=form,
            scenarios=scenarios,
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-unc-1"),
            allow_local=True,
            enqueue_fn=lambda jid: "t-unc",
        )
        # Mark cancelled with zero submissions -> safe idempotent return
        job_unc.status = "cancelled"
        db.commit()
        same_job = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=form,
            scenarios=scenarios,
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-unc-1"),
            allow_local=True,
            enqueue_fn=lambda jid: "t-unc-2",
        )
        assert same_job.id == job_unc.id

        # Mark submission_attempted / uncertain -> automatic retry is blocked
        uref = copy.deepcopy(job_unc.result_reference)
        uref["scenario_checkpoints"]["SC-POS-01"] = {"state": "submission_attempted", "submission_attempted": True}
        job_unc.status = "failed"
        job_unc.result_reference = uref
        db.commit()
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=scenarios,
                approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-unc-1"),
                allow_local=True,
                enqueue_fn=lambda jid: "t-unc-3",
            )
    finally:
        if project_id is not None:
            p = db.query(Project).filter(Project.id == project_id).first()
            if p is not None:
                db.delete(p)
                db.commit()
        db.close()


def test_delivery_prevention_and_echoed_secret_redaction_across_reports_and_evidence() -> None:
    """Covers unsafe email domains, 555/000 phone heuristic removal, verified sinks, and echoed secret redaction in DB/reports/evidence."""
    db = SessionLocal()
    project_id = None
    try:
        user = db.query(User).order_by(User.id.asc()).first()
        proj = Project(
            owner_id=user.id,
            name="Delivery & Redaction Hardening",
            base_url="https://acme.example.test",
            allowed_domains=["example.test"],
            environment_type="staging",
            target_verified=True,
        )
        db.add(proj)
        db.commit()
        db.refresh(proj)
        project_id = proj.id

        svc = AutoSignupBatchService(db)
        form = _sample_form()
        approval = _sample_approval(proj.id, user_id=user.id, batch_id="b-deliv-1", approved_scenario_ids=["SC-POS-01"])

        # 1. Unsafe external email domains rejected (including example.com and unverified approved_test_email_domains)
        ext_email_sc = [
            AutoSignupScenario(
                scenario_id="SC-POS-01",
                category="positive",
                description="External email",
                expected_outcome="Blocked",
                field_values={"email": "qa@example.com", "password": "EchoedSecretPass!88"},
            )
        ]
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=ext_email_sc,
                approval=approval,
                allow_local=True,
                approved_test_email_domains=["example.com"],
                enqueue_fn=lambda jid: "t",
            )

        # 2. 555 and 000 phone heuristics are NO LONGER accepted in non_delivery mode
        for heuristic_phone in ("+15550100199", "0001234567"):
            ph_sc = [
                AutoSignupScenario(
                    scenario_id="SC-POS-01",
                    category="positive",
                    description="Heuristic phone blocked",
                    expected_outcome="Blocked",
                    field_values={"email": "qa@example.test", "phone": heuristic_phone, "password": "EchoedSecretPass!88"},
                )
            ]
            with pytest.raises(AutoSignupAuthorizationError):
                svc.create_and_queue_batch(
                    project=proj,
                    user_id=user.id,
                    target_url="https://acme.example.test/signup",
                    form=form,
                    scenarios=ph_sc,
                    approval=approval,
                    allow_local=True,
                    enqueue_fn=lambda jid: "t",
                )

        # 3. Unverified verified_test_sink (sink_verified=False) rejected; verified_test_sink (sink_verified=True) allowed
        with pytest.raises(AutoSignupAuthorizationError):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=ext_email_sc,
                approval=approval,
                allow_local=True,
                delivery_config=VerifiedDeliveryConfig(
                    mode="verified_test_sink",
                    verified_email_sink_domains=["example.com"],
                    sink_verified=False,
                ),
                enqueue_fn=lambda jid: "t",
            )

        verified_sc = [
            AutoSignupScenario(
                scenario_id="SC-POS-01",
                category="positive",
                description="Verified sink + echoed secret test",
                expected_outcome="Success",
                field_values={
                    "email": "qa@sink.example.com",
                    "phone": "+15550100199",
                    "password": "EchoedSecretPass!88",
                    "otp": "948271",
                },
                sensitive_fields=["password", "otp"],
            )
        ]
        job = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=form,
            scenarios=verified_sc,
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-deliv-verified", approved_scenario_ids=["SC-POS-01"]),
            allow_local=True,
            delivery_config=VerifiedDeliveryConfig(
                mode="verified_test_sink",
                verified_email_sink_domains=["sink.example.com"],
                verified_sms_sink_numbers=["+15550100199"],
                sink_verified=True,
            ),
            enqueue_fn=lambda jid: "t-ver",
        )

        # 4. Echoed secret in server error, validation message, console, network, and report output is scrubbed
        class EchoingExecutor:
            def __init__(self, evidence_collector):
                self.evidence_collector = evidence_collector

            def execute_scenario(self, *, project, target_url, form, scenario, approval, allow_local, test_result):
                art = self.evidence_collector.save_screenshot(test_result, b"\x89PNG\r\n\x1a\nfake", label="echo_test")
                raw_res = AutoSignupExecutionResult(
                    scenario_id=scenario.scenario_id,
                    dataset_id=scenario.dataset_id,
                    execution_state="COMPLETED",
                    functional_outcome="FAILED",
                    outcome_classification="EXPECTED_VALIDATION_ERROR",
                    expected_outcome=scenario.expected_outcome,
                    actual_outcome="Server echoed EchoedSecretPass!88 and OTP 948271",
                    submission_attempted=True,
                    account_creation_confirmed="not_confirmed",
                    validation_errors=[
                        AutoSignupValidationErrorItem(
                            field="password",
                            message="Rejected value EchoedSecretPass!88",
                            source="ui",
                        )
                    ],
                    console_summary={"total_events": 1, "errors": [{"message": "Console leaked EchoedSecretPass!88"}]},
                    network_summary={"captured_requests": 1, "captured_responses": 1, "network_errors": [{"message": "API echoed 948271"}]},
                    evidence_references=[{"artifact_type": "screenshot", "file_path": art.file_path, "note": "EchoedSecretPass!88"}],
                    started_at=utc_now(),
                    finished_at=utc_now(),
                    error_details="Exception echoing EchoedSecretPass!88 and 948271",
                )
                return AutoSignupExecutionResult.model_validate(scrub_scenario_secrets(raw_res.model_dump(mode="json"), scenario))

        out = svc.execute_batch_job(job.id, executor_factory=EchoingExecutor)
        db.refresh(job)

        # Verify zero leakage in BackgroundJob, TestResult, and generated ExecutionReport
        job_blob = json.dumps(
            {
                "req": {k: v for k, v in job.request_payload.items() if k != "encrypted_scenarios"},
                "ref": job.result_reference,
            }
        )
        assert "EchoedSecretPass!88" not in job_blob
        assert "948271" not in job_blob
        assert "[REDACTED]" in job_blob

        run = db.query(TestRun).filter(TestRun.id == out["run_id"]).first()
        res_row = db.query(TestResult).filter(TestResult.test_run_id == run.id).first()
        row_blob = json.dumps(
            {
                "actual": res_row.actual_result,
                "err": res_row.error_description,
                "console": res_row.console_errors,
                "net": res_row.network_errors,
                "req": res_row.redacted_request,
                "snap": res_row.response_snapshot,
            }
        )
        assert "EchoedSecretPass!88" not in row_blob
        assert "948271" not in row_blob

        report = ReportGeneratorService(db).generate_for_run(run)
        report_blob = json.dumps(
            [r.model_dump() if hasattr(r, "model_dump") else r for r in report]
            if isinstance(report, list)
            else (report.model_dump() if hasattr(report, "model_dump") else report),
            default=str,
        )
        assert "EchoedSecretPass!88" not in report_blob
        assert "948271" not in report_blob
    finally:
        if project_id is not None:
            p = db.query(Project).filter(Project.id == project_id).first()
            if p is not None:
                db.delete(p)
                db.commit()
        db.close()


def test_redelivery_counter_reconstruction_pre_submit_crash_and_enqueue_failure() -> None:
    """Covers task redelivery counter reconstruction, execution_started vs submission_attempted, and enqueue failure recovery."""
    db = SessionLocal()
    project_id = None
    try:
        user = db.query(User).order_by(User.id.asc()).first()
        proj = Project(
            owner_id=user.id,
            name="Worker Recovery Hardening",
            base_url="https://acme.example.test",
            allowed_domains=["example.test"],
            environment_type="staging",
            target_verified=True,
        )
        db.add(proj)
        db.commit()
        db.refresh(proj)
        project_id = proj.id

        svc = AutoSignupBatchService(db)
        form = _sample_form()
        scenarios = _sample_scenarios()

        # 1. Enqueue failure -> BackgroundJob and TestRun marked failed (never stuck queued)
        def _failing_enqueue(jid: int):
            raise ConnectionError("Redis broker unreachable")

        with pytest.raises(RuntimeError, match="enqueue failed"):
            svc.create_and_queue_batch(
                project=proj,
                user_id=user.id,
                target_url="https://acme.example.test/signup",
                form=form,
                scenarios=scenarios,
                approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-enq-fail"),
                allow_local=True,
                enqueue_fn=_failing_enqueue,
            )
        failed_enq_job = (
            db.query(BackgroundJob)
            .filter(BackgroundJob.project_id == proj.id, BackgroundJob.job_type == "auto_signup")
            .order_by(BackgroundJob.id.desc())
            .first()
        )
        assert failed_enq_job is not None
        assert failed_enq_job.status == "failed"
        assert failed_enq_job.result_reference["dispatch_state"] == "dispatch_failed"
        failed_enq_run = db.query(TestRun).filter(TestRun.id == failed_enq_job.result_reference["run_id"]).first()
        assert failed_enq_run is not None and failed_enq_run.status == "failed"

        # 2. Undispatched queued job reconciled on stale timeout
        job_undisp = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=form,
            scenarios=scenarios,
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-undisp"),
            allow_local=True,
            enqueue_fn=lambda jid: None,
        )
        job_undisp.updated_at = utc_now() - timedelta(hours=2)
        db.commit()
        reconcile_stale_jobs(db, stale_after_s=60, project_id=proj.id)
        db.refresh(job_undisp)
        assert job_undisp.status == "failed"
        assert job_undisp.result_reference["dispatch_state"] == "dispatch_timeout"

        # 3. Redelivery after SC-POS-01 completed: never re-executed, counters reconstructed from persisted TestResults
        job_redeliv = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=form,
            scenarios=scenarios,
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-redeliv"),
            allow_local=True,
            enqueue_fn=lambda jid: "t-redeliv",
        )
        run_id = job_redeliv.result_reference["run_id"]
        pos_case_id = job_redeliv.request_payload["scenario_case_ids"]["SC-POS-01"]
        db.add(
            TestResult(
                test_run_id=run_id,
                test_case_id=pos_case_id,
                status="passed",
                actual_result="Previously completed",
            )
        )
        rref = copy.deepcopy(job_redeliv.result_reference)
        rref["scenario_checkpoints"]["SC-POS-01"] = {"state": "completed", "submission_attempted": True}
        rref["scenario_results"] = [{"scenario_id": "SC-POS-01", "functional_outcome": "PASSED"}]
        job_redeliv.result_reference = rref
        db.commit()

        redeliv_executed: list[str] = []
        observed_checkpoints: list[str] = []

        class RedeliveryExecutor:
            def __init__(self, ec):
                pass

            def execute_scenario(self, *, scenario, on_before_submit=None, **kwargs):
                redeliv_executed.append(scenario.scenario_id)
                db.refresh(job_redeliv)
                observed_checkpoints.append(job_redeliv.result_reference["scenario_checkpoints"][scenario.scenario_id]["state"])
                if on_before_submit is not None:
                    on_before_submit()
                db.refresh(job_redeliv)
                observed_checkpoints.append(job_redeliv.result_reference["scenario_checkpoints"][scenario.scenario_id]["state"])
                return AutoSignupExecutionResult(
                    scenario_id=scenario.scenario_id,
                    execution_state="COMPLETED",
                    functional_outcome="PASSED",
                    outcome_classification="EXPECTED_VALIDATION_ERROR",
                    expected_outcome=scenario.expected_outcome,
                    actual_outcome="Validated",
                    submission_attempted=True,
                    account_creation_confirmed="not_confirmed",
                    started_at=utc_now(),
                    finished_at=utc_now(),
                )

        redeliv_out = svc.execute_batch_job(job_redeliv.id, executor_factory=RedeliveryExecutor)
        assert redeliv_executed == ["SC-NEG-01"]
        assert observed_checkpoints == ["execution_started", "submission_attempted"]
        assert redeliv_out["batch_status"] == "COMPLETED"
        run_redeliv = db.query(TestRun).filter(TestRun.id == run_id).first()
        assert run_redeliv.passed_tests == 2
        assert run_redeliv.failed_tests == 0
        assert run_redeliv.error_tests == 0

        # 4. Crash during execution_started (before submit) -> execution_failed_before_submit (submission_attempted=False)
        job_pre = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=form,
            scenarios=scenarios,
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-pre-crash"),
            allow_local=True,
            enqueue_fn=lambda jid: "t-pre",
        )
        pref = copy.deepcopy(job_pre.result_reference)
        pref["scenario_checkpoints"]["SC-POS-01"] = {"state": "execution_started", "submission_attempted": False}
        job_pre.result_reference = pref
        db.commit()

        pre_executed: list[str] = []

        class PreCrashExecutor:
            def __init__(self, ec):
                pass

            def execute_scenario(self, *, scenario, **kwargs):
                pre_executed.append(scenario.scenario_id)
                return AutoSignupExecutionResult(
                    scenario_id=scenario.scenario_id,
                    execution_state="COMPLETED",
                    functional_outcome="PASSED",
                    outcome_classification="EXPECTED_VALIDATION_ERROR",
                    expected_outcome=scenario.expected_outcome,
                    actual_outcome="Validated",
                    submission_attempted=True,
                    account_creation_confirmed="not_confirmed",
                    started_at=utc_now(),
                    finished_at=utc_now(),
                )

        pre_out = svc.execute_batch_job(job_pre.id, executor_factory=PreCrashExecutor)
        assert pre_executed == ["SC-NEG-01"]
        db.refresh(job_pre)
        assert job_pre.result_reference["scenario_checkpoints"]["SC-POS-01"]["state"] == "execution_failed_before_submit"
        assert job_pre.result_reference["scenario_checkpoints"]["SC-POS-01"]["submission_attempted"] is False
        assert pre_out["batch_status"] == "PARTIALLY_COMPLETED"
    finally:
        if project_id is not None:
            p = db.query(Project).filter(Project.id == project_id).first()
            if p is not None:
                db.delete(p)
                db.commit()
        db.close()


def test_migration_downgrade_refuses_history_deletion_and_legacy_null_compatibility() -> None:
    """Verify legacy NULL/duplicate non-auto_signup idempotency keys, DB constraint presence, and safe downgrade refusal."""
    from pathlib import Path
    from alembic import command
    from alembic.config import Config
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory
    from sqlalchemy import text

    from app.database.session import engine
    from app.models.project_extras import ProjectDocument

    db = SessionLocal()
    project_id = None
    try:
        user = db.query(User).order_by(User.id.asc()).first()
        proj = Project(
            owner_id=user.id,
            name="Migration & Legacy Compat Project",
            base_url="https://acme.example.test",
            allowed_domains=["example.test"],
            environment_type="staging",
            target_verified=True,
        )
        db.add(proj)
        db.commit()
        db.refresh(proj)
        project_id = proj.id

        # 1. Verify unique constraint exists in MySQL
        idx_count = db.execute(
            text(
                "SELECT COUNT(*) FROM information_schema.table_constraints "
                "WHERE table_schema = DATABASE() AND table_name = 'background_jobs' "
                "AND constraint_name = 'uq_background_jobs_project_auto_signup_idem'"
            )
        ).scalar()
        assert int(idx_count or 0) == 1

        # 2. Multiple legacy website_crawl jobs with NULL and duplicate idempotency_keys coexist cleanly
        j1 = BackgroundJob(project_id=proj.id, user_id=user.id, job_type="website_crawl", status="completed", idempotency_key=None)
        j2 = BackgroundJob(project_id=proj.id, user_id=user.id, job_type="website_crawl", status="completed", idempotency_key=None)
        j3 = BackgroundJob(project_id=proj.id, user_id=user.id, job_type="website_crawl", status="completed", idempotency_key="crawl-same")
        j4 = BackgroundJob(project_id=proj.id, user_id=user.id, job_type="website_crawl", status="completed", idempotency_key="crawl-same")
        # In a table the newest migration added, so that its guard stops the downgrade below.
        newest = ProjectDocument(project_id=proj.id, kind="requirement", name="kept.md", text="Kept")
        db.add_all([j1, j2, j3, j4, newest])
        db.commit()

        # 3. Create an auto_signup job record -> Alembic downgrade must REFUSE without deleting it
        svc = AutoSignupBatchService(db)
        as_job = svc.create_and_queue_batch(
            project=proj,
            user_id=user.id,
            target_url="https://acme.example.test/signup",
            form=_sample_form(),
            scenarios=_sample_scenarios(),
            approval=_sample_approval(proj.id, user_id=user.id, batch_id="b-mig-guard"),
            allow_local=True,
            enqueue_fn=lambda jid: "t-mig",
        )

        alembic_cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        try:
            # The newest migration refuses first, so no table is touched.
            with pytest.raises(RuntimeError, match=r"Refusing to downgrade: \d+ document"):
                command.downgrade(alembic_cfg, "c3a1f8e2b910")
            # The older guard for Auto Signup jobs still refuses as well.
            guarded = ScriptDirectory.from_config(alembic_cfg).get_revision("d4e2a9c1f702").module
            with engine.connect() as conn, Operations.context(MigrationContext.configure(conn)):
                with pytest.raises(RuntimeError, match="Refusing to downgrade: .* Auto Signup"):
                    guarded.downgrade()
        finally:
            command.upgrade(alembic_cfg, "head")

        # Verify the auto_signup record was NOT silently deleted
        db.expire_all()
        still_there = db.query(BackgroundJob).filter(BackgroundJob.id == as_job.id).first()
        assert still_there is not None
    finally:
        if project_id is not None:
            p = db.query(Project).filter(Project.id == project_id).first()
            if p is not None:
                db.delete(p)
                db.commit()
        db.close()
