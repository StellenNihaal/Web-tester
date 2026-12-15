import socket
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.database.base import utc_now
from app.database.session import SessionLocal
from app.models.execution import TestRun
from app.models.job import BackgroundJob
from app.models.project import Project
from app.models.test_case import TestCase
from app.models.user import User
from app.schemas.auto_signup import (
    AutoSignupBatchApproval,
    AutoSignupScenario,
    SignupFieldSchema,
    SignupFormSchema,
)
from app.security.execution_policy import ExecutionPolicyError, enforce_verified_target
from app.security.target_validation import TargetValidationError
from app.services.auto_signup_batch_service import AutoSignupAuthorizationError, AutoSignupBatchService
from app.testing_library import (
    CapabilityDiscoveryResult,
    CapabilityExecutionDispatchRequest,
    CapabilityExecutionDispatcher,
    CapabilityExecutionInput,
    CapabilityPlanItem,
    CapabilityRegistry,
    ExpectedResult,
    FunctionalTestCase,
    TestStep,
    UnifiedTestPlan,
)
from app.testing_library.capabilities import (
    register_api_testing_capability,
    register_auto_signup_capability,
    register_form_testing_capability,
    register_login_testing_capability,
    register_security_testing_capability,
)
from app.workers.jobs_worker import execute_capability_plan_job_sync


@pytest.fixture(autouse=True)
def _mock_test_domain_dns():
    orig_getaddrinfo = socket.getaddrinfo

    def _fake_getaddrinfo(host, port, *args, **kwargs):
        if isinstance(host, str) and (host.endswith(".test") or host == "example.test" or host == "other.test"):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port or 443))]
        return orig_getaddrinfo(host, port, *args, **kwargs)

    with patch("app.security.target_validation.socket.getaddrinfo", side_effect=_fake_getaddrinfo):
        yield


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


def _seed_project(db, *, target_verified: bool = True, allowed_domains: list[str] | None = None):
    uid = uuid.uuid4().hex[:8]
    owner = User(
        email=f"c11_3_owner_{uid}@example.test",
        hashed_password="hashed_password_placeholder",
        full_name="Chunk11.3 Owner",
        is_active=True,
    )
    other = User(
        email=f"c11_3_other_{uid}@example.test",
        hashed_password="hashed_password_placeholder",
        full_name="Chunk11.3 Other",
        is_active=True,
    )
    db.add_all([owner, other])
    db.flush()

    domains = allowed_domains if allowed_domains is not None else ["example.test"]
    project = Project(
        owner_id=owner.id,
        name=f"Chunk11.3 Project {uid}",
        base_url=f"https://{domains[0]}",
        api_base_url=f"https://{domains[0]}",
        allowed_domains=domains,
        environment_type="staging",
        target_verified=target_verified,
    )
    db.add(project)
    db.commit()
    db.refresh(owner)
    db.refresh(other)
    db.refresh(project)
    return owner, other, project


def _make_auto_signup_fixtures(project: Project, owner: User):
    uid = uuid.uuid4().hex[:6]
    form = SignupFormSchema(
        page_url="https://acme.example.test/signup",
        original_url="https://example.test/signup",
        final_url="https://acme.example.test/signup",
        root_domain="example.test",
        tenant_id="acme",
        fields=[SignupFieldSchema(name="email", field_type="email", semantic_type="email", required=True)],
    )
    scenario = AutoSignupScenario(
        scenario_id=f"AS-POS-{uid}",
        category="positive",
        description="Valid signup",
        dataset_id=f"ds-{uid}",
        field_values={"email": "qa@sink.example.invalid"},
        expected_outcome="Account created",
        outcome_classification="EXPECTED_SUCCESS",
    )
    approval = AutoSignupBatchApproval(
        batch_id=f"batch-{uid}",
        project_id=project.id,
        requested_by_user_id=owner.id,
        approved=True,
        approved_by_user_id=owner.id,
        approved_at=utc_now(),
        environment_type="staging",
        approved_scenario_ids=[scenario.scenario_id],
        target_domain="acme.example.test",
        target_url="https://acme.example.test/signup",
    )
    plan = UnifiedTestPlan(
        plan_id=f"plan-as-{uid}",
        project_id=project.id,
        target_url="https://acme.example.test/signup",
        execution_engines_required=["frontend"],
        test_cases=[],
        capability_items=[
            CapabilityPlanItem(
                capability_id="auto_signup",
                module_type="frontend",
                selection_reason="Signup discovered",
                raw_scenarios=[scenario.model_dump(mode="json")],
            )
        ],
    )
    return form, scenario, approval, plan


def test_chunk11_3_auto_signup_deduplication_and_backward_compat(db_session):
    owner, other, project = _seed_project(db_session, target_verified=True, allowed_domains=["example.test"])
    try:
        form, scenario, approval, plan = _make_auto_signup_fixtures(project, owner)
        reg = CapabilityRegistry()
        register_auto_signup_capability(reg, db=db_session)
        enqueue_calls: list[int] = []

        def _enqueue(jid: int) -> str:
            enqueue_calls.append(jid)
            return f"celery-as-{jid}"

        dispatcher = CapabilityExecutionDispatcher(db_session, reg, enqueue_plan_fn=_enqueue)
        req = CapabilityExecutionDispatchRequest(
            project_id=project.id,
            user_id=owner.id,
            plan=plan,
            auto_signup_approval=approval,
            auto_signup_form=form,
            auto_signup_scenarios=[scenario],
            require_verified_target=True,
        )

        # 1. First dispatch: new batch -> deduplicated=False
        res1 = dispatcher.dispatch(req)
        assert len(res1.dispatched_jobs) == 1
        assert res1.dispatched_jobs[0].deduplicated is False
        assert len(enqueue_calls) == 1
        job_id = res1.dispatched_jobs[0].job_id

        # 2. Second dispatch: existing idempotent batch -> deduplicated=True, not queued twice
        res2 = dispatcher.dispatch(req)
        assert len(res2.dispatched_jobs) == 1
        assert res2.dispatched_jobs[0].job_id == job_id
        assert res2.dispatched_jobs[0].deduplicated is True
        assert len(enqueue_calls) == 1

        # 3. Uncertain submission blocks automatic retry
        job_row = db_session.query(BackgroundJob).filter(BackgroundJob.id == job_id).first()
        job_row.result_reference = {
            **(job_row.result_reference or {}),
            "scenario_checkpoints": {scenario.scenario_id: {"state": "submission_attempted", "submission_attempted": True}},
        }
        db_session.commit()
        with pytest.raises(AutoSignupAuthorizationError):
            dispatcher.dispatch(req)

        # 4. Backward compatibility: create_and_queue_batch() still returns BackgroundJob directly
        form2, sc2, app2, _ = _make_auto_signup_fixtures(project, owner)
        batch_svc = AutoSignupBatchService(db_session)
        compat_job = batch_svc.create_and_queue_batch(
            project=project,
            user_id=owner.id,
            target_url="https://acme.example.test/signup",
            form=form2,
            scenarios=[sc2],
            approval=app2,
            enqueue_fn=_enqueue,
        )
        assert isinstance(compat_job, BackgroundJob)

        # 5. Enqueue failure raises RuntimeError and marks job failed (never reports success)
        form3, sc3, app3, plan3 = _make_auto_signup_fixtures(project, owner)

        def _fail_enqueue(_jid: int) -> str:
            raise ConnectionError("Redis unavailable")

        fail_dispatcher = CapabilityExecutionDispatcher(db_session, reg, enqueue_plan_fn=_fail_enqueue)
        with pytest.raises(RuntimeError, match="enqueue failed"):
            fail_dispatcher.dispatch(
                CapabilityExecutionDispatchRequest(
                    project_id=project.id,
                    user_id=owner.id,
                    plan=plan3,
                    auto_signup_approval=app3,
                    auto_signup_form=form3,
                    auto_signup_scenarios=[sc3],
                )
            )
    finally:
        _cleanup_project_graph(db_session, project.id, [owner.id, other.id])


def test_chunk11_3_auto_signup_concurrent_duplicate_dispatch(db_session):
    owner, other, project = _seed_project(db_session, target_verified=True, allowed_domains=["example.test"])
    try:
        form, scenario, approval, plan = _make_auto_signup_fixtures(project, owner)

        def _worker_dispatch(_idx: int):
            s = SessionLocal()
            try:
                reg = CapabilityRegistry()
                register_auto_signup_capability(reg, db=s)
                disp = CapabilityExecutionDispatcher(s, reg, enqueue_plan_fn=lambda jid: f"conc-{jid}")
                res = disp.dispatch(
                    CapabilityExecutionDispatchRequest(
                        project_id=project.id,
                        user_id=owner.id,
                        plan=plan,
                        auto_signup_approval=approval,
                        auto_signup_form=form,
                        auto_signup_scenarios=[scenario],
                    )
                )
                return res.dispatched_jobs[0].job_id, res.dispatched_jobs[0].deduplicated
            finally:
                s.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(_worker_dispatch, [0, 1]))

        job_ids = {o[0] for o in outcomes}
        dedup_flags = [o[1] for o in outcomes]
        assert len(job_ids) == 1
        assert dedup_flags.count(False) == 1
        assert dedup_flags.count(True) == 1
    finally:
        _cleanup_project_graph(db_session, project.id, [owner.id, other.id])


def test_chunk11_3_verified_target_enforcement_all_capabilities_and_worker_revocation(db_session):
    owner, other, unverified_project = _seed_project(
        db_session, target_verified=False, allowed_domains=["example.test"]
    )
    verified_other_project = Project(
        owner_id=owner.id,
        name="Other Verified Project",
        base_url="https://other.test",
        api_base_url="https://other.test",
        allowed_domains=["other.test"],
        environment_type="staging",
        target_verified=True,
    )
    db_session.add(verified_other_project)
    db_session.commit()
    db_session.refresh(verified_other_project)

    try:
        # 1. Caller-supplied target_verified=True in scenario/options does NOT bypass server check
        with pytest.raises(ExecutionPolicyError, match="not verified"):
            enforce_verified_target(
                unverified_project,
                target_url="https://example.test/login",
                require_verified_target=True,
                db=db_session,
                expected_project_id=unverified_project.id,
            )

        # 2. Verification belonging to another project / domain is rejected
        with pytest.raises(ExecutionPolicyError, match="mismatch"):
            enforce_verified_target(
                verified_other_project,
                target_url="https://other.test/login",
                require_verified_target=True,
                db=None,
                expected_project_id=unverified_project.id,
            )
        with pytest.raises(ExecutionPolicyError, match="allowed domains"):
            enforce_verified_target(
                verified_other_project,
                target_url="https://example.test/login",
                require_verified_target=True,
                db=db_session,
                expected_project_id=verified_other_project.id,
            )

        # 3. require_verified_target=False preserves existing permitted behavior
        enforce_verified_target(
            unverified_project,
            target_url="https://example.test/login",
            require_verified_target=False,
            db=db_session,
            expected_project_id=unverified_project.id,
        )

        # 4. Capability adapters (API, Form, Login, Security) validate() and execute() reject unverified targets
        reg = CapabilityRegistry()
        fake_exec = MagicMock()
        register_api_testing_capability(reg, db=db_session, executor_factory=lambda _db: fake_exec)
        register_form_testing_capability(reg, db=db_session, executor_factory=lambda _db: fake_exec)
        register_login_testing_capability(reg, db=db_session, executor_factory=lambda _db: fake_exec)
        register_security_testing_capability(
            reg, db=db_session, frontend_executor_factory=lambda _db: fake_exec, api_executor_factory=lambda _db: fake_exec
        )

        login_fc = FunctionalTestCase(
            test_case_id="LG-V1",
            module="auth",
            feature="login",
            title="Login check",
            description="Login verification test",
            priority="P1",
            severity="medium",
            test_type="positive",
            execution_scope="frontend",
            steps=[TestStep(step_number=1, action="navigate", scope="frontend", description="Open", target="/login", expected_outcome="Opens")],
            expected_results=[ExpectedResult(summary="Opens")],
            capability_id="login_testing",
        )
        sec_fc = login_fc.model_copy(update={"test_case_id": "SEC-V1", "capability_id": "security_testing", "test_type": "security"})

        for cid, scenario_payload in [
            ("api_testing", {"test_case_id": "BE-V1", "request": {"method": "GET", "path": "/health"}, "assertions": {"expected_status_codes": [200]}, "target_verified": True}),
            ("form_testing", {"test_case_id": "FE-V1", "target_route": "/contact", "steps": [{"action": "navigate", "url": "/contact"}], "target_verified": True}),
            ("login_testing", login_fc.model_dump(mode="json")),
            ("security_testing", sec_fc.model_dump(mode="json")),
        ]:
            cap = reg.get(cid)
            with pytest.raises(ExecutionPolicyError):
                cap.execute(
                    CapabilityExecutionInput(
                        project_id=unverified_project.id,
                        target_url="https://example.test/login",
                        scenario=scenario_payload,
                        options={"project": unverified_project, "require_verified_target": True, "target_verified": True},
                    )
                )

            disc = CapabilityDiscoveryResult(
                capability_id=cid,
                project_id=unverified_project.id,
                target_url="https://example.test/login",
                discovered_artifacts={
                    "endpoints": [{"method": "GET", "path": "/health"}],
                    "pages": [{"route_path": "/contact", "url": "https://example.test/contact", "interactive_elements": {"forms": [{"id": "f"}], "buttons": [], "links": []}}],
                    "forms": [{"id": "f"}],
                    "selectors": ["#f"],
                    "auth_observations": {"has_login_form": True},
                },
                metadata={
                    "project": unverified_project,
                    "require_verified_target": True,
                    "approval_status": "approved",
                    "target_verified": True,
                },
            )
            val_res = cap.validate([scenario_payload], disc)
            assert val_res.is_valid is False

        # 5. Dispatch rejection on unverified target + SSRF independence on verified target
        tc = TestCase(
            project_id=unverified_project.id,
            module_type="backend",
            title="[BE-V1] Health",
            description="Health",
            category="functional",
            severity="medium",
            target_identifier="GET /health",
            is_destructive=False,
            structured_definition={"test_case_id": "BE-V1", "request": {"method": "GET", "path": "/health"}, "assertions": {"expected_status_codes": [200]}},
            expected_result="200 OK",
            approval_status="approved",
            approved_by=owner.id,
            approved_at=utc_now(),
        )
        db_session.add(tc)
        db_session.commit()
        db_session.refresh(tc)

        plan_unv = UnifiedTestPlan(
            plan_id="plan-unv",
            project_id=unverified_project.id,
            target_url="https://example.test",
            execution_engines_required=["backend"],
            test_cases=[login_fc.model_copy(update={"test_case_id": "BE-V1", "execution_scope": "backend", "capability_id": "api_testing", "steps": [TestStep(step_number=1, action="request", scope="backend", description="GET", target="/health", expected_outcome="200")]})],
            capability_items=[
                CapabilityPlanItem(
                    capability_id="api_testing",
                    module_type="backend",
                    selection_reason="API",
                    functional_cases=[login_fc.model_copy(update={"test_case_id": "BE-V1", "execution_scope": "backend", "capability_id": "api_testing", "steps": [TestStep(step_number=1, action="request", scope="backend", description="GET", target="/health", expected_outcome="200")]})],
                    raw_scenarios=[{"test_case_db_id": tc.id, "test_case_id": "BE-V1"}],
                )
            ],
        )
        dispatcher = CapabilityExecutionDispatcher(db_session, reg, enqueue_plan_fn=lambda jid: f"t-{jid}")
        with pytest.raises(ExecutionPolicyError, match="not verified"):
            dispatcher.dispatch(
                CapabilityExecutionDispatchRequest(
                    project_id=unverified_project.id,
                    user_id=owner.id,
                    plan=plan_unv,
                    require_verified_target=True,
                )
            )

        # SSRF still rejected even if target_verified=True
        ssrf_plan = plan_unv.model_copy(update={"project_id": verified_other_project.id, "target_url": "http://169.254.169.254/latest/meta-data/"})
        with pytest.raises(TargetValidationError):
            dispatcher.dispatch(
                CapabilityExecutionDispatchRequest(
                    project_id=verified_other_project.id,
                    user_id=owner.id,
                    plan=ssrf_plan,
                    require_verified_target=True,
                )
            )

        # 6. Worker-side re-verification catches revocation between dispatch and execution
        unverified_project.target_verified = True
        db_session.commit()
        disp_ok = dispatcher.dispatch(
            CapabilityExecutionDispatchRequest(
                project_id=unverified_project.id,
                user_id=owner.id,
                plan=plan_unv,
                require_verified_target=True,
            )
        )
        job_id = disp_ok.dispatched_jobs[0].job_id
        run_id = disp_ok.dispatched_jobs[0].run_id

        # Revoke target_verified before worker runs
        unverified_project.target_verified = False
        db_session.commit()

        execute_capability_plan_job_sync(job_id, registry=reg)
        db_session.commit()
        db_session.expire_all()
        job_row = db_session.query(BackgroundJob).filter(BackgroundJob.id == job_id).first()
        run_row = db_session.query(TestRun).filter(TestRun.id == run_id).first()
        assert job_row.status == "failed"
        assert "not verified" in (job_row.error_details or "")
        assert run_row.status == "failed"
    finally:
        _cleanup_project_graph(db_session, verified_other_project.id, [])
        _cleanup_project_graph(db_session, unverified_project.id, [owner.id, other.id])
