"""Scenario-to-TestCase mapping and capability isolation (requires web_tester_test).

Most tests use fake executors that write real TestResult/EvidenceArtifact rows through the worker's own
session. Only test_live_executors_* drives the real ApiExecutor and FrontendExecutor.
"""

import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.orm.attributes import flag_modified

from app.config import settings
from app.database.base import utc_now
from app.database.session import SessionLocal
from app.models.execution import TestResult, TestRun
from app.models.job import BackgroundJob
from app.models.project import Project
from app.models.reporting import BugReport, EvidenceArtifact
from app.models.test_case import TestCase
from app.models.user import User
from app.schemas.test_review import TestCaseUpdate
from app.security.execution_policy import ExecutionPolicyError
from app.services.report_generator import ReportGeneratorService
from app.services.test_review import TestReviewService
from app.testing_library import (
    CapabilityExecutionDispatcher,
    CapabilityExecutionDispatchRequest,
    CapabilityPlanItem,
    CapabilityRegistry,
    ExpectedResult,
    FunctionalTestCase,
    FunctionalTestCasePersistenceBridge,
    TestStep,
    UnifiedTestPlan,
)
from app.testing_library.capabilities import (
    register_api_testing_capability,
    register_form_testing_capability,
    register_login_testing_capability,
    register_security_testing_capability,
)
from app.testing_library.case_mapping import CaseMappingError
from app.workers.jobs_worker import (
    _claim_queued_job,
    execute_capability_plan_job_sync,
    run_capability_plan_job_task,
)

pytestmark = pytest.mark.usefixtures("require_test_database")

PLAN_ID = "plan-11-6"
MODULES = {
    "api_testing": "backend",
    "form_testing": "frontend",
    "login_testing": "frontend",
    "security_testing": "combined",
}


@pytest.fixture()
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture()
def env(db):
    """Two projects for one owner, removed with everything they own afterwards."""
    owner = User(
        email=f"c11_6_{uuid.uuid4().hex[:12]}@example.test",
        hashed_password="placeholder",
        full_name="Chunk 11.6 Owner",
        is_active=True,
    )
    db.add(owner)
    db.flush()
    projects = [
        Project(
            owner_id=owner.id,
            name=f"Chunk 11.6 {n}",
            base_url="http://127.0.0.1:5099",
            api_base_url="http://127.0.0.1:5099",
            allowed_domains=["127.0.0.1"],
            environment_type="staging",
        )
        for n in range(2)
    ]
    db.add_all(projects)
    db.commit()
    owner_id, project_id, other_id = owner.id, projects[0].id, projects[1].id
    yield SimpleNamespace(owner_id=owner_id, project_id=project_id, other_project_id=other_id)

    db.rollback()
    ids = [project_id, other_id]
    for model in (BackgroundJob, TestRun, TestCase):
        db.query(model).filter(model.project_id.in_(ids)).delete(synchronize_session=False)
    db.query(Project).filter(Project.id.in_(ids)).delete(synchronize_session=False)
    db.query(User).filter(User.id == owner_id).delete(synchronize_session=False)
    db.commit()


def scenario(case_id: str, capability_id: str, scope: str | None = None) -> FunctionalTestCase:
    scope = scope or ("backend" if capability_id == "api_testing" else "frontend")
    backend = scope == "backend"
    return FunctionalTestCase(
        test_case_id=case_id,
        module="core",
        feature=capability_id,
        title=f"Scenario {case_id}",
        description=f"Scenario {case_id} for {capability_id}",
        test_type="security" if capability_id == "security_testing" else "positive",
        execution_scope=scope,
        steps=[
            TestStep(
                step_number=1,
                action="api_request" if backend else "navigate",
                scope=scope,
                description="Run step",
                target=f"/{case_id.lower()}",
                endpoint_method="GET" if backend else None,
                expected_outcome="Succeeds",
            )
        ],
        expected_results=[ExpectedResult(summary=f"Expected {case_id}")],
        capability_id=capability_id,
    )


def add_case(db, env, fc: FunctionalTestCase, *, project_id=None, status="approved", **sdef) -> int:
    """Persist a labelled TestCase row for a scenario; sdef overrides the persisted identity."""
    backend = fc.execution_scope == "backend"
    definition = {
        "test_case_id": fc.test_case_id,
        "functional_case_id": fc.test_case_id,
        "capability_id": fc.capability_id,
        "plan_id": PLAN_ID,
        **sdef,
    }
    row = TestCase(
        project_id=project_id or env.project_id,
        module_type="backend" if backend else "frontend",
        title=f"[{fc.test_case_id}] {fc.title}",
        description=fc.description,
        category="functional",
        severity="medium",
        target_identifier=fc.steps[0].target,
        is_destructive=False,
        structured_definition={k: v for k, v in definition.items() if v is not None},
        expected_result=f"Expected {fc.test_case_id}",
        approval_status=status,
        approved_by=env.owner_id if status == "approved" else None,
        approved_at=utc_now() if status == "approved" else None,
    )
    db.add(row)
    db.commit()
    return row.id


def item(capability_id: str, cases: list[FunctionalTestCase], raw: list[dict]) -> CapabilityPlanItem:
    return CapabilityPlanItem(
        capability_id=capability_id,
        module_type=MODULES.get(capability_id, "frontend"),
        selection_reason="test",
        functional_cases=cases,
        raw_scenarios=raw,
    )


def ref(db_id: int, case_id: str | None = None, **extra) -> dict:
    return {"test_case_db_id": db_id, **({"test_case_id": case_id} if case_id else {}), **extra}


class Executors:
    """Fake engines recording what ran. Like production, adapters are built on the worker's session."""

    def __init__(self, statuses: dict[int, str] | None = None, *, silent=(), on_run=None) -> None:
        self.statuses = statuses or {}
        self.silent = set(silent)  # cases that finish without writing a TestResult
        self.on_run = on_run
        self.calls: list[tuple[str, int]] = []
        self.seen: list[tuple[str, int, str]] = []  # (capability, TestCase ID, scenario ID)

    def _run(self, session, engine, test_run, project, test_cases, **kwargs):
        assert kwargs["finalize_run"] is False  # the worker owns counters and the report
        for tc in test_cases:
            self.calls.append((engine, tc.id))
            if self.on_run is not None:
                self.on_run(tc.id)
            if tc.id in self.silent:
                continue
            result = TestResult(
                test_run_id=test_run.id,
                test_case_id=tc.id,
                status=self.statuses.get(tc.id, "passed"),
                duration_ms=5,
                actual_result=f"ran {tc.id}",
            )
            session.add(result)
            session.flush()
            session.add(
                EvidenceArtifact(
                    test_result_id=result.id,
                    artifact_type="log",
                    file_path=f"logs/case_{tc.id}.log",
                    mime_type="text/plain",
                    size_bytes=1,
                )
            )
        session.commit()
        session.refresh(test_run)
        return test_run

    def _engine(self, engine: str):
        return lambda session: SimpleNamespace(execute_run=partial(self._run, session, engine))

    def registry(self, session) -> CapabilityRegistry:
        reg = CapabilityRegistry()
        frontend, backend = self._engine("frontend"), self._engine("backend")
        register_api_testing_capability(reg, db=session, executor_factory=backend)
        register_form_testing_capability(reg, db=session, executor_factory=frontend)
        register_login_testing_capability(reg, db=session, executor_factory=frontend)
        register_security_testing_capability(
            reg, db=session, frontend_executor_factory=frontend, api_executor_factory=backend
        )
        for cid in MODULES:
            cap = reg.get(cid)
            cap.execute = partial(self._record, cid, cap.execute)
        return reg

    def _record(self, cid, execute, ctx):
        self.seen.append((cid, ctx.options["test_case"].id, ctx.scenario["test_case_id"]))
        return execute(ctx)

    def installed(self):
        """Make the worker's default registry use these engines."""
        return patch("app.workers.jobs_worker._default_capability_registry", side_effect=self.registry)


def run_job(job_id: int, executors: Executors) -> dict:
    with executors.installed():
        return execute_capability_plan_job_sync(job_id)


def state(job) -> tuple:
    """(job status, run status, total, passed, failed, error) as committed."""
    with SessionLocal() as fresh:
        run = fresh.get(TestRun, job.run_id)
        return (
            fresh.get(BackgroundJob, job.job_id).status, run.status,
            run.total_tests, run.passed_tests, run.failed_tests, run.error_tests,
        )


def dispatch(db, env, items, *, plan_id=PLAN_ID, project_id=None, **overrides):
    project_id = project_id or env.project_id
    dispatcher = CapabilityExecutionDispatcher(
        db,
        Executors().registry(db),
        enqueue_plan_fn=lambda job_id: f"task-{job_id}",
        auto_signup_batch_factory=overrides.pop("auto_signup_batch_factory", None),
    )
    return dispatcher.dispatch(
        CapabilityExecutionDispatchRequest(
            project_id=project_id,
            user_id=env.owner_id,
            plan=UnifiedTestPlan(
                plan_id=plan_id,
                project_id=project_id,
                target_url="http://127.0.0.1:5099",
                capability_items=items,
            ),
            allow_local=True,
            **overrides,
        )
    )


def job_count(env) -> int:
    with SessionLocal() as fresh:
        return fresh.query(BackgroundJob).filter(BackgroundJob.project_id == env.project_id).count()


def assert_rejected(db, env, reason: str, items, **overrides) -> None:
    """The whole plan is refused and nothing is queued."""
    with pytest.raises(CaseMappingError) as exc:
        dispatch(db, env, items, **overrides)
    assert exc.value.code == f"CASE_MAPPING_{reason}"
    assert job_count(env) == 0


# --- Integration: interleaved IDs across capabilities ----------------------------------------


def test_interleaved_multi_capability_plan_runs_each_case_once_with_its_own_scenario(db, env):
    cases = {
        cid: [scenario(f"{prefix}-{n}", cid) for n in (1, 2)]
        for cid, prefix in (
            ("api_testing", "BE"), ("form_testing", "FE"),
            ("login_testing", "LG"), ("security_testing", "SEC"),
        )
    }
    # DB order is reversed and interleaved: SEC-2, LG-2, FE-2, BE-2, SEC-1, LG-1, FE-1, BE-1.
    ids = {
        fc.test_case_id: add_case(db, env, fc)
        for n in (1, 0)
        for cid in reversed(cases)
        for fc in [cases[cid][n]]
    }
    executors = Executors({ids["BE-2"]: "failed"})

    # Raw scenarios are deliberately in the opposite order to the functional cases.
    res = dispatch(
        db, env,
        [item(cid, fcs, [ref(ids[fc.test_case_id]) for fc in reversed(fcs)]) for cid, fcs in cases.items()],
        approved_test_case_db_ids=list(ids.values()),
    )
    jobs = {j.capability_id: j for j in res.dispatched_jobs}
    assert set(jobs) == set(cases)

    real_report, reported = ReportGeneratorService.generate_for_run, []

    def report_spy(self, test_run, *args, **kwargs):
        reported.append(test_run.id)
        return real_report(self, test_run, *args, **kwargs)

    with patch.object(ReportGeneratorService, "generate_for_run", autospec=True, side_effect=report_spy):
        summaries = {cid: run_job(j.job_id, executors)["report_summary"] for cid, j in jobs.items()}
    assert sorted(reported) == sorted(j.run_id for j in jobs.values())

    assert executors.seen == [
        (cid, ids[fc.test_case_id], fc.test_case_id) for cid, fcs in cases.items() for fc in fcs
    ]
    assert executors.calls == [
        ("backend" if cid == "api_testing" else "frontend", ids[fc.test_case_id])
        for cid, fcs in cases.items()
        for fc in fcs
    ]
    for cid, job in jobs.items():
        assert state(job) == (
            ("completed", "completed", 2, 1, 1, 0) if cid == "api_testing" else ("completed", "completed", 2, 2, 0, 0)
        )
    with SessionLocal() as fresh:
        for cid, job in jobs.items():
            results = fresh.get(TestRun, job.run_id).results
            assert {r.test_case_id for r in results} == {ids[fc.test_case_id] for fc in cases[cid]}
            for result in results:
                assert [a.file_path for a in result.artifacts] == [f"logs/case_{result.test_case_id}.log"]
    # Security summaries carry evidence references: each must point at its own case's artifact.
    assert [
        (r["scenario_id"], [e["file_path"] for e in r["evidence_refs"]])
        for r in summaries["security_testing"]["results"]
    ] == [(c, [f"logs/case_{ids[c]}.log"]) for c in ("SEC-1", "SEC-2")]


def test_bridge_maps_reordered_raw_scenarios_by_id(db, env):
    first, second = scenario("BE-1", "api_testing"), scenario("BE-2", "api_testing")
    raw = [
        {"test_case_id": "BE-2", "request": {"method": "GET", "path": "/two"}},
        {"test_case_id": "BE-1", "request": {"method": "GET", "path": "/one"}},
    ]
    plan = UnifiedTestPlan(
        plan_id=PLAN_ID,
        project_id=env.project_id,
        target_url="http://127.0.0.1:5099",
        capability_items=[item("api_testing", [first, second], raw)],
    )
    bridge = FunctionalTestCasePersistenceBridge(db)
    persisted, result = bridge.persist_plan_cases(plan, project_id=env.project_id, user_id=env.owner_id)

    for case_id, path in (("BE-1", "/one"), ("BE-2", "/two")):
        row = db.get(TestCase, result.plan_case_map[f"api_testing:{case_id}"])
        assert row.structured_definition["functional_case_id"] == case_id
        assert row.structured_definition["request"]["path"] == path
        assert row.approval_status == "pending"
    for entry in persisted.capability_items[0].raw_scenarios:
        assert entry["test_case_db_id"] == result.plan_case_map[f"api_testing:{entry['test_case_id']}"]
        assert (entry["capability_id"], entry["plan_id"]) == ("api_testing", PLAN_ID)

    _, repeat = bridge.persist_plan_cases(persisted, project_id=env.project_id, user_id=env.owner_id)
    assert repeat.created_case_ids == []
    assert repeat.plan_case_map == result.plan_case_map


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        ([{"request": {"method": "GET", "path": "/x"}}], "MISSING"),
        ([{"test_case_id": "BE-9"}], "MISSING"),
        ([{"test_case_id": "BE-1"}, {"test_case_id": "BE-1"}], "DUPLICATE"),
        ([{"test_case_id": "BE-1", "functional_case_id": "BE-2"}], "MISMATCH"),
        ([{"test_case_id": "BE-1", "plan_id": "other"}], "MISMATCH"),
    ],
)
def test_bridge_rejects_unattributable_raw_scenarios(db, env, raw, reason):
    plan = UnifiedTestPlan(
        plan_id=PLAN_ID,
        project_id=env.project_id,
        target_url="http://127.0.0.1:5099",
        capability_items=[item("api_testing", [scenario("BE-1", "api_testing")], raw)],
    )
    with pytest.raises(CaseMappingError) as exc:
        FunctionalTestCasePersistenceBridge(db).persist_plan_cases(plan, project_id=env.project_id)
    assert exc.value.code == f"CASE_MAPPING_{reason}"
    assert db.query(TestCase).filter(TestCase.project_id == env.project_id).count() == 0


# --- Capability isolation --------------------------------------------------------------------


def test_approved_ids_are_split_by_persisted_capability(db, env):
    cases = {
        "login_testing": scenario("LG-1", "login_testing"),
        "api_testing": scenario("BE-1", "api_testing"),
        "form_testing": scenario("FE-1", "form_testing"),
        "security_testing": scenario("SEC-1", "security_testing"),
    }
    ids = {cid: add_case(db, env, fc) for cid, fc in cases.items()}
    # No raw mapping at all: only the flat approved list is supplied.
    res = dispatch(
        db, env,
        [item(cid, [fc], []) for cid, fc in reversed(cases.items())],
        approved_test_case_db_ids=list(ids.values()),
    )
    payloads = {j.capability_id: db.get(BackgroundJob, j.job_id).request_payload for j in res.dispatched_jobs}
    assert {cid: p["test_case_ids"] for cid, p in payloads.items()} == {cid: [i] for cid, i in ids.items()}
    for cid, payload in payloads.items():
        assert payload["case_mapping"] == {str(ids[cid]): cases[cid].test_case_id}


@pytest.mark.parametrize("wrong", ["login_testing", "security_testing", "form_testing"])
def test_case_of_another_capability_is_rejected(db, env, wrong):
    row_id = add_case(db, env, scenario("XX-1", "form_testing" if wrong != "form_testing" else "login_testing"))
    assert_rejected(db, env, "MISMATCH", [item(wrong, [scenario("XX-1", wrong)], [ref(row_id, "XX-1")])])


def test_unlabelled_generator_rows_work_only_for_api_and_form(db, env):
    unlabelled = {"functional_case_id": None, "capability_id": None, "plan_id": None}
    be, fe = scenario("BE-1", "api_testing"), scenario("FE-1", "form_testing")
    be_id, fe_id = add_case(db, env, be, **unlabelled), add_case(db, env, fe, **unlabelled)

    assert_rejected(
        db, env, "MISMATCH", [item("login_testing", [scenario("FE-1", "login_testing")], [ref(fe_id)])]
    )
    res = dispatch(db, env, [item("api_testing", [be], [ref(be_id)]), item("form_testing", [fe], [ref(fe_id)])])
    assert [j.job_type for j in res.dispatched_jobs] == ["backend_execution", "frontend_execution"]


def test_module_type_must_match_capability_and_scenario(db, env):
    frontend_row = add_case(db, env, scenario("BE-1", "api_testing", scope="frontend"))
    assert_rejected(
        db, env, "MISMATCH", [item("api_testing", [scenario("BE-1", "api_testing")], [ref(frontend_row)])]
    )
    sec_row = add_case(db, env, scenario("SEC-1", "security_testing", scope="backend"))
    assert_rejected(
        db, env, "MISMATCH", [item("security_testing", [scenario("SEC-1", "security_testing")], [ref(sec_row)])]
    )


@pytest.mark.parametrize("scope", ["frontend", "backend"])
def test_security_cases_route_to_their_own_engine(db, env, scope):
    fc = scenario("SEC-1", "security_testing", scope=scope)
    row_id = add_case(db, env, fc)
    job = dispatch(db, env, [item("security_testing", [fc], [ref(row_id)])]).dispatched_jobs[0]
    assert job.job_type == f"{scope}_execution"
    executors = Executors()
    run_job(job.job_id, executors)
    assert executors.calls == [(scope, row_id)]
    assert state(job) == ("completed", "completed", 1, 1, 0, 0)


def test_security_batch_mixing_engines_is_blocked(db, env):
    fe = scenario("SEC-1", "security_testing")
    be = scenario("SEC-2", "security_testing", scope="backend")
    raw = [ref(add_case(db, env, fc)) for fc in (fe, be)]
    res = dispatch(db, env, [item("security_testing", [fe, be], raw)])
    assert res.dispatched_jobs == []
    assert "Mixed frontend and backend" in res.blocked_capabilities["security_testing"]
    assert job_count(env) == 0


# --- Invalid mappings ------------------------------------------------------------------------


def test_missing_mapping_is_rejected(db, env):
    one, two = scenario("LG-1", "login_testing"), scenario("LG-2", "login_testing")
    row_id = add_case(db, env, one)
    assert_rejected(db, env, "MISSING", [item("login_testing", [one, two], [ref(row_id, "LG-1")])])
    assert_rejected(db, env, "MISSING", [item("login_testing", [one], [ref(2**62, "LG-1")])])


def test_duplicate_functional_case_id_is_rejected(db, env):
    fc = scenario("LG-1", "login_testing")
    first, second = add_case(db, env, fc), add_case(db, env, fc)
    assert_rejected(db, env, "DUPLICATE", [item("login_testing", [fc, fc], [ref(first)])])
    assert_rejected(db, env, "DUPLICATE", [item("login_testing", [fc], [ref(first), ref(second)])])
    # Two approved rows for one scenario: ambiguous, so neither is picked.
    assert_rejected(
        db, env, "DUPLICATE", [item("login_testing", [fc], [])], approved_test_case_db_ids=[first, second]
    )


def test_duplicate_test_case_db_id_is_rejected(db, env):
    one, two = scenario("LG-1", "login_testing"), scenario("LG-2", "login_testing")
    row_id = add_case(db, env, one)
    assert_rejected(db, env, "DUPLICATE", [item("login_testing", [one, two], [ref(row_id), ref(row_id)])])
    # The same row reused for another scenario is a mismatch.
    assert_rejected(
        db, env, "MISMATCH", [item("login_testing", [one, two], [ref(row_id, "LG-1"), ref(row_id, "LG-2")])]
    )


def test_mismatched_plan_and_capability_metadata_is_rejected(db, env):
    fc = scenario("LG-1", "login_testing")
    other_plan_row = add_case(db, env, fc, plan_id="another-plan")
    assert_rejected(db, env, "MISMATCH", [item("login_testing", [fc], [ref(other_plan_row)])])

    row_id = add_case(db, env, fc)
    for forged in ({"plan_id": "another-plan"}, {"capability_id": "form_testing"}):
        assert_rejected(db, env, "MISMATCH", [item("login_testing", [fc], [ref(row_id, **forged)])])


def test_unrelated_approved_id_is_rejected(db, env):
    fc = scenario("LG-1", "login_testing")
    row_id, extra = add_case(db, env, fc), add_case(db, env, scenario("LG-7", "login_testing"))
    assert_rejected(
        db, env, "MISMATCH", [item("login_testing", [fc], [ref(row_id)])],
        approved_test_case_db_ids=[row_id, extra],
    )


def test_cross_project_reference_is_rejected(db, env):
    fc = scenario("LG-1", "login_testing")
    foreign = add_case(db, env, fc, project_id=env.other_project_id)
    assert_rejected(db, env, "MISSING", [item("login_testing", [fc], [ref(foreign)])])
    assert_rejected(db, env, "MISSING", [item("login_testing", [fc], [])], approved_test_case_db_ids=[foreign])


def test_one_bad_capability_prevents_dispatch_of_the_rest(db, env):
    good, pending = scenario("BE-1", "api_testing"), scenario("LG-1", "login_testing")
    good_id, pending_id = add_case(db, env, good), add_case(db, env, pending, status="pending")
    with pytest.raises(ExecutionPolicyError, match="unapproved"):
        dispatch(
            db, env,
            [item("api_testing", [good], [ref(good_id)]), item("login_testing", [pending], [ref(pending_id)])],
        )
    assert job_count(env) == 0


def test_review_edit_cannot_change_plan_assignment(db, env):
    row_id = add_case(db, env, scenario("BE-1", "api_testing"))
    edited = TestReviewService(db).update_test_case(
        db.get(TestCase, row_id),
        TestCaseUpdate(
            structured_definition={
                "test_case_id": "BE-1",
                "request": {"method": "GET", "path": "/edited"},
                "assertions": {"expected_status_codes": [200]},
                "capability_id": "security_testing",
                "plan_id": "forged",
            }
        ),
    )
    assert edited.structured_definition["request"]["path"] == "/edited"
    assert edited.structured_definition["capability_id"] == "api_testing"
    assert edited.structured_definition["plan_id"] == PLAN_ID
    assert edited.approval_status == "invalidated"


# --- Blocking, delegation and duplicate execution --------------------------------------------


def test_mixed_workflow_is_blocked_while_other_capabilities_run(db, env):
    mixed = scenario("FE-1", "form_testing").model_copy(
        update={
            "execution_scope": "combined",
            "steps": [*scenario("FE-1", "form_testing").steps,
                      scenario("FE-1", "api_testing").steps[0].model_copy(update={"step_number": 2})],
        }
    )
    api = scenario("BE-1", "api_testing")
    mixed_id = add_case(db, env, scenario("FE-1", "form_testing"))
    api_id = add_case(db, env, api)
    res = dispatch(
        db, env,
        [item("form_testing", [mixed], [ref(mixed_id)]), item("api_testing", [api], [ref(api_id)])],
        approved_test_case_db_ids=[mixed_id, api_id],
    )
    assert set(res.blocked_capabilities) == {"form_testing"}
    assert [j.capability_id for j in res.dispatched_jobs] == ["api_testing"]


def test_auto_signup_stays_delegated_and_unmapped(db, env):
    api = scenario("BE-1", "api_testing")
    api_id = add_case(db, env, api)
    batch = MagicMock()
    batch.create_and_queue_batch.return_value = SimpleNamespace(
        id=999, status="queued", result_reference={"run_id": 777}
    )
    signup = item("auto_signup", [scenario("AS-1", "auto_signup")], [{"scenario_id": "AS-1"}])
    request = CapabilityExecutionDispatchRequest.model_construct(
        project_id=env.project_id,
        user_id=env.owner_id,
        plan=UnifiedTestPlan(
            plan_id=PLAN_ID,
            project_id=env.project_id,
            target_url="http://127.0.0.1:5099",
            capability_items=[signup, item("api_testing", [api], [ref(api_id)])],
        ),
        allow_local=True,
        auto_signup_approval=object(),
        auto_signup_form=object(),
        auto_signup_scenarios=[object()],
    )
    res = CapabilityExecutionDispatcher(
        db,
        Executors().registry(db),
        enqueue_plan_fn=lambda job_id: f"task-{job_id}",
        auto_signup_batch_factory=lambda _db: batch,
    ).dispatch(request)
    batch.create_and_queue_batch.assert_called_once()
    assert [(j.capability_id, j.job_type) for j in res.dispatched_jobs] == [
        ("auto_signup", "auto_signup"), ("api_testing", "backend_execution"),
    ]
    assert res.dispatched_jobs[0].job_id == 999


def test_duplicate_celery_delivery_executes_once(db, env):
    fc = scenario("BE-1", "api_testing")
    row_id = add_case(db, env, fc)
    job = dispatch(db, env, [item("api_testing", [fc], [ref(row_id)])]).dispatched_jobs[0]
    executors = Executors()

    with SessionLocal() as other:
        other.get(BackgroundJob, job.job_id).status = "running"  # another worker already took it
        other.commit()
    assert run_job(job.job_id, executors)["skipped"] is True
    with SessionLocal() as other:
        other.get(BackgroundJob, job.job_id).status = "queued"
        other.commit()

    # .apply() runs the real Celery task body in-process; no broker is involved.
    with executors.installed():
        outputs = [run_capability_plan_job_task.apply(args=[job.job_id]).get() for _ in range(3)]
    assert [bool(o.get("skipped")) for o in outputs] == [False, True, True]
    assert executors.calls == [("backend", row_id)]
    assert state(job) == ("completed", "completed", 1, 1, 0, 0)


def test_concurrent_workers_execute_a_job_once(db, env):
    fc = scenario("BE-1", "api_testing")
    row_id = add_case(db, env, fc)
    job = dispatch(db, env, [item("api_testing", [fc], [ref(row_id)])]).dispatched_jobs[0]
    executors = Executors(on_run=lambda _id: time.sleep(0.3))  # keep the winner busy
    barrier = threading.Barrier(4)

    def worker(_):
        barrier.wait()
        return execute_capability_plan_job_sync(job.job_id)

    with executors.installed(), ThreadPoolExecutor(max_workers=4) as pool:
        outputs = list(pool.map(worker, range(4)))
    assert sum(1 for o in outputs if o.get("skipped")) == 3
    assert executors.calls == [("backend", row_id)]
    assert state(job) == ("completed", "completed", 1, 1, 0, 0)


def test_claim_has_exactly_one_winner_under_contention(db, env):
    jobs = [
        BackgroundJob(
            project_id=env.project_id, user_id=env.owner_id, job_type="backend_execution",
            status="queued", progress_percent=0,
        )
        for _ in range(15)
    ]
    db.add_all(jobs)
    db.commit()
    job_ids = [j.id for j in jobs]
    db.commit()
    barrier = threading.Barrier(4)

    def claim_all(_):
        won = []
        with SessionLocal() as session:
            for job_id in job_ids:
                barrier.wait()
                if _claim_queued_job(session, job_id) is not None:
                    won.append(job_id)
        return won

    with ThreadPoolExecutor(max_workers=4) as pool:
        winners = [job_id for won in pool.map(claim_all, range(4)) for job_id in won]
    assert sorted(winners) == sorted(job_ids)


def test_concurrent_dispatch_queues_one_job(db, env):
    fc = scenario("BE-1", "api_testing")
    row_id = add_case(db, env, fc)

    def run(_):
        with SessionLocal() as session:
            return dispatch(session, env, [item("api_testing", [fc], [ref(row_id)])]).dispatched_jobs[0]

    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = list(pool.map(run, range(4)))
    assert len({j.job_id for j in jobs}) == 1
    assert [j.deduplicated for j in jobs].count(False) == 1


# --- Worker revalidation ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "tamper",
    [
        lambda p: p.update(case_mapping={k: "LG-9" for k in p["case_mapping"]}),
        lambda p: p.update(test_case_ids=p["test_case_ids"] * 2),
        lambda p: p.update(functional_cases=p["functional_cases"] * 2),
        lambda p: p.update(capability_id="form_testing"),
        lambda p: p.update(plan_id="another-plan"),
    ],
)
def test_worker_rejects_inconsistent_payload(db, env, tamper):
    fc = scenario("LG-1", "login_testing")
    row_id = add_case(db, env, fc)
    executors = Executors()
    job = dispatch(db, env, [item("login_testing", [fc], [ref(row_id)])]).dispatched_jobs[0]
    with SessionLocal() as other:
        stored = other.get(BackgroundJob, job.job_id)
        payload = dict(stored.request_payload)
        tamper(payload)
        stored.request_payload = payload
        other.commit()

    assert run_job(job.job_id, executors)["status"] == "failed"
    assert executors.calls == []
    assert state(job)[:2] == ("failed", "failed")


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (lambda tc, env: tc.structured_definition.update(capability_id="form_testing"), "assigned to capability"),
        (lambda tc, env: tc.structured_definition.update(plan_id="another-plan"), "belongs to plan"),
        (lambda tc, env: tc.structured_definition.update(functional_case_id="LG-9"), "is functional case"),
        (lambda tc, env: setattr(tc, "project_id", env.other_project_id), "do not exist or do not belong"),
        (lambda tc, env: setattr(tc, "module_type", "backend"), "backend case in a frontend job"),
        (lambda tc, env: setattr(tc, "approval_status", "invalidated"), "unapproved"),
    ],
    ids=["capability", "plan", "functional-id", "project", "module", "approval"],
)
def test_worker_detects_rows_changed_after_dispatch(db, env, change, error):
    fc = scenario("LG-1", "login_testing")
    row_id = add_case(db, env, fc)
    job = dispatch(db, env, [item("login_testing", [fc], [ref(row_id)])]).dispatched_jobs[0]
    with SessionLocal() as other:
        row = other.get(TestCase, row_id)
        row.structured_definition = dict(row.structured_definition)
        change(row, env)
        flag_modified(row, "structured_definition")
        other.commit()

    executors = Executors()
    assert error in run_job(job.job_id, executors)["error"]
    assert executors.calls == []
    assert state(job)[:2] == ("failed", "failed")


def test_worker_maps_jobs_queued_before_case_mapping_existed(db, env):
    one, two = scenario("LG-1", "login_testing"), scenario("LG-2", "login_testing")
    two_id, one_id = add_case(db, env, two), add_case(db, env, one)
    job = dispatch(
        db, env, [item("login_testing", [one, two], [ref(one_id), ref(two_id)])]
    ).dispatched_jobs[0]
    with SessionLocal() as other:
        stored = other.get(BackgroundJob, job.job_id)
        payload = {k: v for k, v in stored.request_payload.items() if k != "case_mapping"}
        stored.request_payload = {**payload, "test_case_ids": sorted(payload["test_case_ids"])}
        other.commit()

    executors = Executors()
    run_job(job.job_id, executors)
    assert sorted(executors.seen) == sorted([("login_testing", one_id, "LG-1"), ("login_testing", two_id, "LG-2")])
    assert state(job) == ("completed", "completed", 2, 2, 0, 0)


# --- Results, terminal states and reports ----------------------------------------------------


def _two_api_cases(db, env):
    """Two API cases whose plan order is the reverse of their database order."""
    one, two = scenario("BE-1", "api_testing"), scenario("BE-2", "api_testing")
    two_id, one_id = add_case(db, env, two), add_case(db, env, one)
    job = dispatch(
        db, env, [item("api_testing", [one, two], [ref(one_id), ref(two_id)])]
    ).dispatched_jobs[0]
    return job, one_id, two_id


def test_case_without_a_result_does_not_inherit_another_cases_result(db, env):
    job, one_id, two_id = _two_api_cases(db, env)
    out = run_job(job.job_id, Executors(silent=[two_id]))
    assert [(r["scenario_id"], r["functional_outcome"], r["execution_state"]) for r in out["report_summary"]["results"]] == [
        ("BE-1", "PASSED", "COMPLETED"), ("BE-2", "INCONCLUSIVE", "EXECUTION_ERROR"),
    ]
    with SessionLocal() as fresh:
        assert [r.test_case_id for r in fresh.get(TestRun, job.run_id).results] == [one_id]


def test_failed_case_report_points_at_the_right_test_case(db, env):
    job, one_id, two_id = _two_api_cases(db, env)
    states_at_report = []
    real = ReportGeneratorService.generate_for_run

    def spy(service, test_run):
        states_at_report.append(state(job)[1:])
        return real(service, test_run)

    with patch.object(ReportGeneratorService, "generate_for_run", autospec=True, side_effect=spy):
        executors = Executors({two_id: "failed"})
        run_job(job.job_id, executors)
        assert run_job(job.job_id, executors)["skipped"] is True

    # Reported once, only after the whole run was finalized.
    assert states_at_report == [("completed", 2, 1, 1, 0)]
    assert state(job) == ("completed", "completed", 2, 1, 1, 0)
    with SessionLocal() as fresh:
        results = {r.test_case_id: r for r in fresh.get(TestRun, job.run_id).results}
        assert results[one_id].status == "passed" and results[two_id].status == "failed"
        bugs = fresh.query(BugReport).filter(BugReport.project_id == env.project_id).all()
        assert [b.test_result_id for b in bugs] == [results[two_id].id]


def test_crashing_case_fails_job_and_keeps_other_results(db, env):
    job, one_id, two_id = _two_api_cases(db, env)

    def crash_first(case_id):
        if case_id == one_id:
            raise RuntimeError("executor crashed")

    executors = Executors(on_run=crash_first)
    out = run_job(job.job_id, executors)
    assert out["case_errors"] == [f"TestCase #{one_id}: executor crashed"]
    assert state(job) == ("failed", "failed", 1, 1, 0, 0)
    with SessionLocal() as fresh:
        assert [r.test_case_id for r in fresh.get(TestRun, job.run_id).results] == [two_id]
    assert run_job(job.job_id, executors)["skipped"] is True
    assert state(job)[:2] == ("failed", "failed")


def test_cancellation_mid_run_stops_remaining_cases_and_stays_cancelled(db, env):
    job, one_id, _ = _two_api_cases(db, env)

    def cancel(_case_id):
        with SessionLocal() as other:
            other.get(BackgroundJob, job.job_id).status = "cancelled"
            other.commit()

    executors = Executors(on_run=cancel)
    with patch.object(ReportGeneratorService, "generate_for_run") as report:
        run_job(job.job_id, executors)
    report.assert_not_called()
    assert executors.calls == [("backend", one_id)]
    assert state(job) == ("cancelled", "cancelled", 1, 1, 0, 0)
    assert run_job(job.job_id, executors)["skipped"] is True
    assert state(job)[:2] == ("cancelled", "cancelled")


# --- Live executors --------------------------------------------------------------------------


@pytest.fixture()
def local_site():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            found = self.path in ("/", "/login", "/health")
            body = f"<html><head><title>Site {self.path}</title></head><body><h1>Hi</h1></body></html>".encode()
            self.server.paths.append(self.path)
            self.send_response(200 if found else 404)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.paths = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def test_live_executors_run_each_capability_through_the_worker(db, env, local_site, monkeypatch, tmp_path):
    """Default registry, real ApiExecutor (HTTP) and real FrontendExecutor (headless Chromium)."""
    monkeypatch.setattr(settings, "STORAGE_DIR", str(tmp_path))
    project = db.get(Project, env.project_id)
    project.base_url = project.api_base_url = f"http://127.0.0.1:{local_site.server_address[1]}"
    db.commit()

    def request(path):
        return {"request": {"method": "GET", "path": path}, "assertions": {"expected_status_codes": [200]}}

    def page(path, title=None):
        return {"start_url": path, "steps": [
            {"action": "navigate", "url": path}, {"action": "assert_title", "expected_text": title or f"Site {path}"},
        ]}

    definitions = {
        ("security_testing", "SEC-1"): page("/"),
        ("login_testing", "LG-1"): page("/login"),
        ("api_testing", "BE-2"): request("/missing"),  # 404: a genuine failure
        ("form_testing", "FE-2"): page("/"),
        ("form_testing", "FE-1"): page("/", title="Wrong title"),  # a failed step must not stop FE-2
        ("api_testing", "BE-1"): request("/health"),
    }
    cases = {key: scenario(key[1], key[0]) for key in definitions}
    ids = {key: add_case(db, env, cases[key], **sdef) for key, sdef in definitions.items()}
    items = [
        item(cid, [cases[k] for k in sorted(cases) if k[0] == cid], [ref(ids[k]) for k in cases if k[0] == cid])
        for cid in MODULES
    ]
    jobs = {j.capability_id: j for j in dispatch(db, env, items).dispatched_jobs}
    for job in jobs.values():
        execute_capability_plan_job_sync(job.job_id)

    assert {cid: state(job) for cid, job in jobs.items()} == {
        "api_testing": ("completed", "completed", 2, 1, 1, 0),
        "form_testing": ("completed", "completed", 2, 1, 1, 0),
        "login_testing": ("completed", "completed", 1, 1, 0, 0),
        "security_testing": ("completed", "completed", 1, 1, 0, 0),
    }
    assert {"/", "/login", "/health", "/missing"} <= set(local_site.paths)
    with SessionLocal() as fresh:
        api = {r.test_case_id: r for r in fresh.get(TestRun, jobs["api_testing"].run_id).results}
        assert api[ids["api_testing", "BE-1"]].http_status_code == 200
        assert api[ids["api_testing", "BE-2"]].http_status_code == 404
        bugs = fresh.query(BugReport).filter(BugReport.project_id == env.project_id).all()
        browser = {
            r.test_case_id: r
            for cid in ("form_testing", "login_testing", "security_testing")
            for r in fresh.get(TestRun, jobs[cid].run_id).results
        }
        assert {case_id: r.status for case_id, r in browser.items()} == {
            ids["form_testing", "FE-1"]: "failed",
            ids["form_testing", "FE-2"]: "passed",
            ids["login_testing", "LG-1"]: "passed",
            ids["security_testing", "SEC-1"]: "passed",
        }
        assert sorted(b.test_result_id for b in bugs) == sorted(
            [api[ids["api_testing", "BE-2"]].id, browser[ids["form_testing", "FE-1"]].id]
        )
        for result in browser.values():
            assert result.artifacts
            # run_<run>_result_<result>_<label>.png, ..._trace.zip, or run_<run>_result_<result>.webm
            own_file = re.compile(rf"run_{result.test_run_id}_result_{result.id}[_.]")
            assert all(own_file.search(a.file_path) for a in result.artifacts), [a.file_path for a in result.artifacts]
