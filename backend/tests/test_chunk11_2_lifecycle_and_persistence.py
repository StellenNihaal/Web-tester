import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.automation.api_executor import ApiExecutor
from app.automation.frontend_executor import FrontendExecutor
from app.database.base import utc_now
from app.database.session import SessionLocal
from app.models.execution import TestResult, TestRun
from app.models.job import BackgroundJob
from app.models.project import Project
from app.models.test_case import TestCase
from app.models.user import User
from app.security.execution_policy import ExecutionPolicyError
from app.testing_library import (
    CapabilityExecutionDispatchRequest,
    CapabilityExecutionDispatcher,
    CapabilityExecutionResult,
    CapabilityPlanItem,
    CapabilityRegistry,
    ExpectedResult,
    FunctionalTestCase,
    FunctionalTestCasePersistenceBridge,
    TestData,
    TestStep,
    UnifiedTestPlan,
)
from app.testing_library.capabilities import (
    register_api_testing_capability,
    register_form_testing_capability,
    register_login_testing_capability,
    register_security_testing_capability,
)
from app.workers.jobs_worker import execute_capability_plan_job_sync


@pytest.fixture()
def db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.rollback()
        db.close()


def _cleanup_project_graph(db, project_id: int | None, user_ids: list[int]) -> None:
    try:
        if project_id is not None:
            db.query(BackgroundJob).filter(BackgroundJob.project_id == project_id).delete(synchronize_session=False)
            db.query(TestRun).filter(TestRun.project_id == project_id).delete(synchronize_session=False)
            db.query(TestCase).filter(TestCase.project_id == project_id).delete(synchronize_session=False)
            db.query(Project).filter(Project.id == project_id).delete(synchronize_session=False)
        if user_ids:
            db.query(User).filter(User.id.in_(user_ids)).delete(synchronize_session=False)
        db.commit()
    except Exception:
        db.rollback()


def _seed_project(db):
    uid = uuid.uuid4().hex[:8]
    owner = User(
        email=f"c11_2_owner_{uid}@example.test",
        hashed_password="hashed_password_placeholder",
        full_name="Chunk11.2 Owner",
        is_active=True,
    )
    other = User(
        email=f"c11_2_other_{uid}@example.test",
        hashed_password="hashed_password_placeholder",
        full_name="Chunk11.2 Other",
        is_active=True,
    )
    db.add_all([owner, other])
    db.flush()

    project = Project(
        owner_id=owner.id,
        name=f"Chunk11.2 Project {uid}",
        base_url="http://127.0.0.1:5099",
        api_base_url="http://127.0.0.1:5099",
        allowed_domains=["127.0.0.1"],
        environment_type="staging",
        target_verified=True,
    )
    db.add(project)
    db.commit()
    db.refresh(owner)
    db.refresh(other)
    db.refresh(project)
    return owner, other, project


def _make_approved_case(
    db,
    *,
    project_id: int,
    user_id: int,
    module_type: str,
    tc_code: str,
    target: str,
    capability_id: str,
) -> TestCase:
    sdef = (
        {
            "test_case_id": tc_code,
            "request": {"method": "GET", "path": target},
            "assertions": {"expected_status_codes": [200]},
            "capability_id": capability_id,
        }
        if module_type == "backend"
        else {
            "test_case_id": tc_code,
            "start_url": target,
            "steps": [{"action": "navigate", "url": target}],
            "capability_id": capability_id,
        }
    )
    tc = TestCase(
        project_id=project_id,
        module_type=module_type,
        title=f"[{tc_code}] Test",
        description=f"Test {tc_code}",
        category="functional",
        severity="medium",
        target_identifier=f"GET {target}" if module_type == "backend" else target,
        is_destructive=False,
        structured_definition=sdef,
        expected_result="Expected outcome",
        approval_status="approved",
        approved_by=user_id,
        approved_at=utc_now(),
        created_by_ai=True,
    )
    db.add(tc)
    db.commit()
    db.refresh(tc)
    return tc


def _make_functional_case(
    tc_id: str,
    *,
    capability_id: str,
    scope: str = "frontend",
    secret_val: str | None = None,
) -> FunctionalTestCase:
    step_inputs: dict[str, str] = {"username": "qa@example.test"}
    data_inputs: dict[str, str] = {"username": "qa@example.test"}
    refs: list[dict[str, str]] = [{"type": capability_id, "route": "/login"}]
    if secret_val is not None:
        step_inputs["password"] = "{{AUTH_PASSWORD}}"
        data_inputs["password"] = "{{AUTH_PASSWORD}}"
        refs[0]["authorization"] = f"Bearer {secret_val}"
    return FunctionalTestCase(
        test_case_id=tc_id,
        module="auth" if capability_id == "login_testing" else "security",
        feature=capability_id,
        title=f"{capability_id} scenario {tc_id}",
        description=f"Detailed scenario {tc_id}",
        priority="P1",
        severity="high",
        test_type="positive" if capability_id == "login_testing" else "security",
        execution_scope=scope,  # type: ignore[arg-type]
        steps=[
            TestStep(
                step_number=1,
                action="navigate" if scope == "frontend" else "request",
                scope="frontend" if scope == "frontend" else "backend",
                description="Execute step",
                target="/login" if scope == "frontend" else "/api/auth",
                input_data=step_inputs,
                expected_outcome="Step succeeds",
            )
        ],
        test_data=TestData(is_synthetic=True, inputs=data_inputs),
        expected_results=[ExpectedResult(summary="Expected behavior")],
        capability_id=capability_id,
        source_discovery_refs=refs,
    )


def _fake_executor_factory(db, statuses_by_tc_id: dict[int, str]):
    """Build a fake executor factory that records TestResult rows and honors finalize_run."""
    def _factory(_db):
        exec_obj = MagicMock()

        def _execute_run(test_run, project, test_cases, **kwargs):
            finalize_run = kwargs.get("finalize_run", True)
            for tc in test_cases:
                st = statuses_by_tc_id.get(tc.id, "passed")
                res = TestResult(
                    test_run_id=test_run.id,
                    test_case_id=tc.id,
                    status=st,
                    duration_ms=12,
                    actual_result=f"Status {st}",
                )
                db.add(res)
            if finalize_run:
                test_run.total_tests = len(test_cases)
                test_run.passed_tests = sum(1 for tc in test_cases if statuses_by_tc_id.get(tc.id, "passed") == "passed")
                test_run.failed_tests = sum(1 for tc in test_cases if statuses_by_tc_id.get(tc.id, "passed") == "failed")
                test_run.error_tests = 0
                test_run.status = "completed"
                test_run.finished_at = utc_now()
            db.commit()
            if test_run in db:
                db.refresh(test_run)
            return test_run

        exec_obj.execute_run.side_effect = _execute_run
        return exec_obj

    return _factory


def test_chunk11_2_backend_two_cases_aggregate_and_single_report(db_session):
    owner, other, project = _seed_project(db_session)
    try:
        tc1 = _make_approved_case(
            db_session, project_id=project.id, user_id=owner.id, module_type="backend", tc_code="BE-001", target="/health", capability_id="api_testing"
        )
        tc2 = _make_approved_case(
            db_session, project_id=project.id, user_id=owner.id, module_type="backend", tc_code="BE-002", target="/status", capability_id="api_testing"
        )
        fc1 = _make_functional_case("BE-001", capability_id="api_testing", scope="backend")
        fc2 = _make_functional_case("BE-002", capability_id="api_testing", scope="backend")

        plan = UnifiedTestPlan(
            plan_id="plan-be-2",
            project_id=project.id,
            target_url="http://127.0.0.1:5099",
            execution_engines_required=["backend"],
            test_cases=[fc1, fc2],
            capability_items=[
                CapabilityPlanItem(
                    capability_id="api_testing",
                    module_type="backend",
                    selection_reason="API endpoints discovered",
                    functional_cases=[fc1, fc2],
                    raw_scenarios=[
                        {"test_case_db_id": tc1.id, "test_case_id": "BE-001"},
                        {"test_case_db_id": tc2.id, "test_case_id": "BE-002"},
                    ],
                )
            ],
        )

        reg = CapabilityRegistry()
        register_api_testing_capability(
            reg,
            db=db_session,
            executor_factory=_fake_executor_factory(db_session, {tc1.id: "passed", tc2.id: "failed"}),
        )
        dispatcher = CapabilityExecutionDispatcher(db_session, reg, enqueue_plan_fn=lambda jid: f"task-{jid}")
        dispatch_res = dispatcher.dispatch(
            CapabilityExecutionDispatchRequest(project_id=project.id, user_id=owner.id, plan=plan, allow_local=True)
        )
        job_id = dispatch_res.dispatched_jobs[0].job_id
        run_id = dispatch_res.dispatched_jobs[0].run_id

        with patch("app.services.report_generator.ReportGeneratorService.generate_for_run", return_value=[]) as mock_gen:
            out = execute_capability_plan_job_sync(job_id, registry=reg)
            assert mock_gen.call_count == 1

        db_session.commit()
        db_session.expire_all()
        run_row = db_session.query(TestRun).filter(TestRun.id == run_id).first()
        job_row = db_session.query(BackgroundJob).filter(BackgroundJob.id == job_id).first()
        assert run_row.status == "completed"
        assert run_row.finished_at is not None
        assert run_row.total_tests == 2
        assert run_row.passed_tests == 1
        assert run_row.failed_tests == 1
        assert run_row.error_tests == 0
        assert job_row.status == "completed"
        assert job_row.progress_percent == 100
        assert out["run_id"] == run_id
    finally:
        _cleanup_project_graph(db_session, project.id, [owner.id, other.id])


def test_chunk11_2_frontend_multiple_cases_and_multi_capability_run(db_session):
    owner, other, project = _seed_project(db_session)
    try:
        fe1 = _make_approved_case(
            db_session, project_id=project.id, user_id=owner.id, module_type="frontend", tc_code="FE-001", target="/form", capability_id="form_testing"
        )
        fe2 = _make_approved_case(
            db_session, project_id=project.id, user_id=owner.id, module_type="frontend", tc_code="FE-002", target="/contact", capability_id="form_testing"
        )
        lg1 = _make_approved_case(
            db_session, project_id=project.id, user_id=owner.id, module_type="frontend", tc_code="LG-001", target="/login", capability_id="login_testing"
        )

        plan = UnifiedTestPlan(
            plan_id="plan-multi-fe",
            project_id=project.id,
            target_url="http://127.0.0.1:5099",
            execution_engines_required=["frontend"],
            test_cases=[
                _make_functional_case("FE-001", capability_id="form_testing"),
                _make_functional_case("FE-002", capability_id="form_testing"),
                _make_functional_case("LG-001", capability_id="login_testing"),
            ],
            capability_items=[
                CapabilityPlanItem(
                    capability_id="form_testing",
                    module_type="frontend",
                    selection_reason="Forms",
                    functional_cases=[
                        _make_functional_case("FE-001", capability_id="form_testing"),
                        _make_functional_case("FE-002", capability_id="form_testing"),
                    ],
                    raw_scenarios=[
                        {"test_case_db_id": fe1.id, "test_case_id": "FE-001"},
                        {"test_case_db_id": fe2.id, "test_case_id": "FE-002"},
                    ],
                ),
                CapabilityPlanItem(
                    capability_id="login_testing",
                    module_type="frontend",
                    selection_reason="Login",
                    functional_cases=[_make_functional_case("LG-001", capability_id="login_testing")],
                    raw_scenarios=[{"test_case_db_id": lg1.id, "test_case_id": "LG-001"}],
                ),
            ],
        )

        reg = CapabilityRegistry()
        fake_exec = _fake_executor_factory(db_session, {fe1.id: "passed", fe2.id: "passed", lg1.id: "passed"})
        register_form_testing_capability(reg, db=db_session, executor_factory=fake_exec)
        register_login_testing_capability(reg, db=db_session, executor_factory=fake_exec)

        dispatcher = CapabilityExecutionDispatcher(db_session, reg, enqueue_plan_fn=lambda jid: f"task-{jid}")
        dispatch_res = dispatcher.dispatch(
            CapabilityExecutionDispatchRequest(project_id=project.id, user_id=owner.id, plan=plan, allow_local=True)
        )
        assert len(dispatch_res.dispatched_jobs) == 2

        with patch("app.services.report_generator.ReportGeneratorService.generate_for_run", return_value=[]):
            for dj in dispatch_res.dispatched_jobs:
                execute_capability_plan_job_sync(dj.job_id, registry=reg)

        db_session.commit()
        db_session.expire_all()
        form_run = db_session.query(TestRun).filter(TestRun.id == dispatch_res.dispatched_jobs[0].run_id).first()
        login_run = db_session.query(TestRun).filter(TestRun.id == dispatch_res.dispatched_jobs[1].run_id).first()
        assert form_run.total_tests == 2 and form_run.passed_tests == 2 and form_run.status == "completed"
        assert login_run.total_tests == 1 and login_run.passed_tests == 1 and login_run.status == "completed"
    finally:
        _cleanup_project_graph(db_session, project.id, [owner.id, other.id])


def test_chunk11_2_cancellation_and_midway_failure_and_report_error(db_session):
    owner, other, project = _seed_project(db_session)
    try:
        tc1 = _make_approved_case(
            db_session, project_id=project.id, user_id=owner.id, module_type="backend", tc_code="BE-C1", target="/c1", capability_id="api_testing"
        )
        tc2 = _make_approved_case(
            db_session, project_id=project.id, user_id=owner.id, module_type="backend", tc_code="BE-C2", target="/c2", capability_id="api_testing"
        )
        plan = UnifiedTestPlan(
            plan_id="plan-cancel",
            project_id=project.id,
            target_url="http://127.0.0.1:5099",
            execution_engines_required=["backend"],
            test_cases=[
                _make_functional_case("BE-C1", capability_id="api_testing", scope="backend"),
                _make_functional_case("BE-C2", capability_id="api_testing", scope="backend"),
            ],
            capability_items=[
                CapabilityPlanItem(
                    capability_id="api_testing",
                    module_type="backend",
                    selection_reason="API",
                    functional_cases=[
                        _make_functional_case("BE-C1", capability_id="api_testing", scope="backend"),
                        _make_functional_case("BE-C2", capability_id="api_testing", scope="backend"),
                    ],
                    raw_scenarios=[
                        {"test_case_db_id": tc1.id, "test_case_id": "BE-C1"},
                        {"test_case_db_id": tc2.id, "test_case_id": "BE-C2"},
                    ],
                )
            ],
        )

        # 1) Cancellation midway after case 1
        reg = CapabilityRegistry()
        register_api_testing_capability(
            reg,
            db=db_session,
            executor_factory=_fake_executor_factory(db_session, {tc1.id: "passed", tc2.id: "passed"}),
        )
        dispatcher = CapabilityExecutionDispatcher(db_session, reg, enqueue_plan_fn=lambda jid: f"task-{jid}")
        res_cancel = dispatcher.dispatch(
            CapabilityExecutionDispatchRequest(project_id=project.id, user_id=owner.id, plan=plan, allow_local=True)
        )
        cancel_job_id = res_cancel.dispatched_jobs[0].job_id
        cancel_run_id = res_cancel.dispatched_jobs[0].run_id

        with patch("app.workers.jobs_worker._is_job_cancelled", side_effect=[False, True, True]), patch(
            "app.services.report_generator.ReportGeneratorService.generate_for_run", return_value=[]
        ) as mock_rep:
            execute_capability_plan_job_sync(cancel_job_id, registry=reg)
            assert mock_rep.call_count == 0

        db_session.commit()
        db_session.expire_all()
        c_run = db_session.query(TestRun).filter(TestRun.id == cancel_run_id).first()
        c_job = db_session.query(BackgroundJob).filter(BackgroundJob.id == cancel_job_id).first()
        assert c_run.status == "cancelled"
        assert c_run.total_tests == 1
        assert c_run.passed_tests == 1
        assert c_job.status == "cancelled"

        # 2) Midway capability exception preserves case 1 result and marks run/job failed
        plan2 = plan.model_copy(update={"plan_id": "plan-fail-mid"})
        mock_cap = MagicMock()
        call_count = {"n": 0}

        def _cap_exec(exec_in):
            call_count["n"] += 1
            if call_count["n"] == 1:
                db_session.add(
                    TestResult(
                        test_run_id=exec_in.options["test_run"].id,
                        test_case_id=exec_in.options["test_case"].id,
                        status="passed",
                        duration_ms=5,
                    )
                )
                db_session.commit()
                return CapabilityExecutionResult(
                    capability_id="api_testing",
                    scenario_id="BE-C1",
                    execution_state="COMPLETED",
                    functional_outcome="PASSED",
                )
            raise RuntimeError("Worker capability crash midway")

        mock_cap.execute.side_effect = _cap_exec
        mock_cap.summarize_for_report.return_value = {"capability_id": "api_testing"}
        mock_reg = MagicMock()
        mock_reg.is_registered.return_value = True
        mock_reg.get.return_value = mock_cap

        res_fail = dispatcher.dispatch(
            CapabilityExecutionDispatchRequest(project_id=project.id, user_id=owner.id, plan=plan2, allow_local=True)
        )
        fail_job_id = res_fail.dispatched_jobs[0].job_id
        fail_run_id = res_fail.dispatched_jobs[0].run_id
        with patch("app.services.report_generator.ReportGeneratorService.generate_for_run", return_value=[]):
            execute_capability_plan_job_sync(fail_job_id, registry=mock_reg)

        db_session.commit()
        db_session.expire_all()
        f_run = db_session.query(TestRun).filter(TestRun.id == fail_run_id).first()
        f_job = db_session.query(BackgroundJob).filter(BackgroundJob.id == fail_job_id).first()
        assert f_run.status == "failed"
        assert f_run.total_tests == 1
        assert f_run.passed_tests == 1
        assert f_job.status == "failed"

        # 3) Report-generation failure does not erase persisted TestResults
        plan3 = plan.model_copy(update={"plan_id": "plan-rep-err"})
        res_rep = dispatcher.dispatch(
            CapabilityExecutionDispatchRequest(project_id=project.id, user_id=owner.id, plan=plan3, allow_local=True)
        )
        rep_job_id = res_rep.dispatched_jobs[0].job_id
        rep_run_id = res_rep.dispatched_jobs[0].run_id
        with patch(
            "app.services.report_generator.ReportGeneratorService.generate_for_run",
            side_effect=RuntimeError("Report storage error"),
        ):
            out_rep = execute_capability_plan_job_sync(rep_job_id, registry=reg)

        db_session.commit()
        db_session.expire_all()
        r_run = db_session.query(TestRun).filter(TestRun.id == rep_run_id).first()
        r_results = db_session.query(TestResult).filter(TestResult.test_run_id == rep_run_id).all()
        assert r_run.status == "completed"
        assert r_run.total_tests == 2
        assert len(r_results) == 2
        assert "report_warning" in out_rep
    finally:
        _cleanup_project_graph(db_session, project.id, [owner.id, other.id])


def test_chunk11_2_executor_backward_compatibility_default_finalization(db_session):
    owner, other, project = _seed_project(db_session)
    try:
        tc_be = _make_approved_case(
            db_session, project_id=project.id, user_id=owner.id, module_type="backend", tc_code="BE-BC", target="/bc", capability_id="api_testing"
        )
        run_be = TestRun(project_id=project.id, module_type="backend", status="queued", total_tests=1, created_by=owner.id)
        db_session.add(run_be)
        db_session.commit()
        db_session.refresh(run_be)

        api_exec = ApiExecutor(db_session)
        with patch.object(api_exec, "_execute_single_api_test", return_value="passed"), patch(
            "app.automation.api_executor.sync_playwright"
        ) as mock_pw, patch(
            "app.services.report_generator.ReportGeneratorService.generate_for_run", return_value=[]
        ) as mock_gen:
            mock_pw.return_value.__enter__.return_value.request.new_context.return_value = MagicMock()
            completed = api_exec.execute_run(run_be, project, [tc_be])
            assert completed.status == "completed"
            assert completed.passed_tests == 1
            assert completed.finished_at is not None
            assert mock_gen.call_count == 1

        tc_fe = _make_approved_case(
            db_session, project_id=project.id, user_id=owner.id, module_type="frontend", tc_code="FE-BC", target="/bc", capability_id="form_testing"
        )
        run_fe = TestRun(project_id=project.id, module_type="frontend", status="queued", total_tests=1, created_by=owner.id)
        db_session.add(run_fe)
        db_session.commit()
        db_session.refresh(run_fe)

        fe_exec = FrontendExecutor(db_session)
        with patch.object(fe_exec, "_execute_single_test", return_value="passed"), patch(
            "app.automation.frontend_executor.BrowserManager"
        ), patch(
            "app.automation.frontend_executor.ExecutionRecoveryService.recover_browser_if_needed"
        ), patch(
            "app.services.report_generator.ReportGeneratorService.generate_for_run", return_value=[]
        ) as mock_gen_fe:
            completed_fe = fe_exec.execute_run(run_fe, project, [tc_fe])
            assert completed_fe.status == "completed"
            assert completed_fe.passed_tests == 1
            assert completed_fe.finished_at is not None
            assert mock_gen_fe.call_count == 1
    finally:
        _cleanup_project_graph(db_session, project.id, [owner.id, other.id])


def test_chunk11_2_persistence_bridge_login_security_idempotency_and_approval(db_session):
    owner, other, project = _seed_project(db_session)
    try:
        existing_api_tc = _make_approved_case(
            db_session, project_id=project.id, user_id=owner.id, module_type="backend", tc_code="BE-EX", target="/ex", capability_id="api_testing"
        )
        login_fc = _make_functional_case("LG-001", capability_id="login_testing", scope="frontend", secret_val="SuperSecretPass123!")
        sec_fc = _make_functional_case("SEC-001", capability_id="security_testing", scope="frontend")
        api_fc = _make_functional_case("BE-EX", capability_id="api_testing", scope="backend")

        plan = UnifiedTestPlan(
            plan_id="plan-persist-001",
            project_id=project.id,
            target_url="http://127.0.0.1:5099",
            execution_engines_required=["frontend", "backend"],
            test_cases=[login_fc, sec_fc, api_fc],
            capability_items=[
                CapabilityPlanItem(
                    capability_id="login_testing",
                    module_type="frontend",
                    selection_reason="Login",
                    functional_cases=[login_fc],
                    raw_scenarios=[],
                ),
                CapabilityPlanItem(
                    capability_id="security_testing",
                    module_type="frontend",
                    selection_reason="Security",
                    functional_cases=[sec_fc],
                    raw_scenarios=[],
                ),
                CapabilityPlanItem(
                    capability_id="api_testing",
                    module_type="backend",
                    selection_reason="API",
                    functional_cases=[api_fc],
                    raw_scenarios=[{"test_case_db_id": existing_api_tc.id, "test_case_id": "BE-EX"}],
                ),
                CapabilityPlanItem(
                    capability_id="auto_signup",
                    module_type="frontend",
                    selection_reason="Signup",
                    functional_cases=[],
                    raw_scenarios=[],
                ),
            ],
        )

        bridge = FunctionalTestCasePersistenceBridge(db_session)
        persisted_plan, res1 = bridge.persist_plan_cases(plan, project_id=project.id, user_id=owner.id)
        assert len(res1.created_case_ids) == 2
        assert existing_api_tc.id in res1.reused_case_ids
        assert "auto_signup" in res1.skipped_capabilities

        # Verify automatic approval, secret redaction, and round-trip
        for cid in res1.created_case_ids:
            row = db_session.query(TestCase).filter(TestCase.id == cid).first()
            assert row.approval_status == "approved"
            assert row.approved_by is None  # no person did it
            assert row.approved_at is not None
            assert "SuperSecretPass123!" not in str(row.structured_definition)
            assert row.structured_definition["plan_id"] == "plan-persist-001"
            assert row.structured_definition["capability_id"] in {"login_testing", "security_testing"}
            rt = FunctionalTestCase.from_structured_definition(row.structured_definition)
            assert rt.test_case_id in {"LG-001", "SEC-001"}

        # Idempotent repeat persistence reuses same TestCase IDs without duplicates
        persisted_plan_2, res2 = bridge.persist_plan_cases(plan, project_id=project.id, user_id=owner.id)
        assert res2.created_case_ids == []
        assert set(res1.created_case_ids).issubset(set(res2.reused_case_ids))

        # Cross-project isolation
        with pytest.raises(ExecutionPolicyError):
            bridge.persist_plan_cases(plan, project_id=project.id + 999999, user_id=owner.id)

        # Dispatch blocked while a test is rejected
        for cid in res1.created_case_ids:
            db_session.query(TestCase).filter(TestCase.id == cid).update({"approval_status": "rejected", "approved_at": None})
        db_session.commit()
        reg = CapabilityRegistry()
        register_login_testing_capability(reg, db=db_session)
        register_security_testing_capability(reg, db=db_session)
        register_api_testing_capability(reg, db=db_session)
        dispatcher = CapabilityExecutionDispatcher(db_session, reg, enqueue_plan_fn=lambda jid: f"task-{jid}")

        with pytest.raises(ExecutionPolicyError):
            dispatcher.dispatch(
                CapabilityExecutionDispatchRequest(
                    project_id=project.id,
                    user_id=owner.id,
                    plan=persisted_plan,
                    allow_local=True,
                )
            )

        # Server-side approval enables dispatch
        for cid in res1.created_case_ids:
            row = db_session.query(TestCase).filter(TestCase.id == cid).first()
            row.approval_status = "approved"
            row.approved_by = owner.id
            row.approved_at = utc_now()
        db_session.commit()

        disp_res = dispatcher.dispatch(
            CapabilityExecutionDispatchRequest(
                project_id=project.id,
                user_id=owner.id,
                plan=persisted_plan,
                allow_local=True,
            )
        )
        assert len(disp_res.dispatched_jobs) == 3
    finally:
        _cleanup_project_graph(db_session, project.id, [owner.id, other.id])
