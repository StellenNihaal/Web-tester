"""Project target configuration and fail-closed verification tests (requires web_tester_test)."""

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.projects import _apply_target_config
from app.database.base import utc_now
from app.database.session import SessionLocal
from app.models.execution import TestRun
from app.models.job import BackgroundJob
from app.models.project import Project
from app.models.test_case import TestCase
from app.models.user import User
from app.security.access_control import SESSION_COOKIE_NAME, create_session_token
from app.schemas.project import ProjectUpdate
from app.security.execution_policy import ExecutionPolicyError, enforce_verified_target
from app.security.target_validation import TargetValidationError, validate_target_url
from app.testing_library import (
    CapabilityDiscoveryResult,
    CapabilityExecutionDispatcher,
    CapabilityExecutionDispatchRequest,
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
    register_form_testing_capability,
    register_login_testing_capability,
    register_security_testing_capability,
)
from app.workers.jobs_worker import execute_capability_plan_job_sync

pytestmark = pytest.mark.usefixtures("require_test_database")

PROJECTS = "/api/v1/projects"
BASE = "https://app.example.com"
TARGET = f"{BASE}/login"


@pytest.fixture()
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture()
def make_project(db):
    """Create committed projects owned by a throwaway user and remove them afterwards."""
    owner = User(
        email=f"c11_5_{uuid.uuid4().hex[:12]}@example.test",
        hashed_password="placeholder",
        full_name="Chunk 11.5 Owner",
        is_active=True,
    )
    db.add(owner)
    db.commit()
    owner_id = owner.id
    ids: list[int] = []

    def _make(**overrides) -> Project:
        values = {
            "owner_id": owner_id,
            "name": "Chunk 11.5",
            "base_url": BASE,
            "api_base_url": "https://api.example.com",
            "allowed_domains": ["app.example.com", "api.example.com"],
            "environment_type": "staging",
            "target_verified": True,
            "verification_token": "old-token",
            **overrides,
        }
        project = Project(**values)
        db.add(project)
        db.commit()
        db.refresh(project)
        ids.append(project.id)
        return project

    yield _make

    db.rollback()
    for model in (BackgroundJob, TestRun, TestCase):
        db.query(model).filter(model.project_id.in_(ids)).delete(synchronize_session=False)
    db.query(Project).filter(Project.id.in_(ids)).delete(synchronize_session=False)
    db.query(User).filter(User.id == owner_id).delete(synchronize_session=False)
    db.commit()


def _headers(db, project: Project) -> dict[str, str]:
    return {"Cookie": f"{SESSION_COOKIE_NAME}={create_session_token(db.get(User, project.owner_id))}"}


def _persisted(project_id: int) -> SimpleNamespace:
    with SessionLocal() as fresh:
        p = fresh.get(Project, project_id)
        return SimpleNamespace(
            base_url=p.base_url,
            api_base_url=p.api_base_url,
            allowed_domains=p.allowed_domains,
            target_verified=p.target_verified,
            verification_token=p.verification_token,
            name=p.name,
        )


def _enforce(project, db, **overrides) -> None:
    kwargs = {
        "target_url": TARGET,
        "require_verified_target": True,
        "db": db,
        "expected_project_id": getattr(project, "id", None),
        **overrides,
    }
    enforce_verified_target(project, **kwargs)


# --- Project configuration -------------------------------------------------------------------


def test_create_ignores_client_verification_fields(client):
    resp = client.post(
        PROJECTS,
        json={"name": "C11.5", "base_url": BASE, "target_verified": True, "verification_token": "x"},
    )
    assert resp.status_code == 201, resp.text
    project_id = resp.json()["id"]
    try:
        assert resp.json()["target_verified"] is False
        assert resp.json()["allowed_domains"] == ["app.example.com"]
        assert "verification_token" not in resp.json()
        assert _persisted(project_id).target_verified is False
        assert _persisted(project_id).verification_token is None
    finally:
        client.delete(f"{PROJECTS}/{project_id}")


def test_update_ignores_client_verification_fields(client, db, make_project):
    project = make_project(target_verified=False, verification_token=None)
    resp = client.patch(
        f"{PROJECTS}/{project.id}",
        headers=_headers(db, project),
        json={"target_verified": True, "verification_token": "x"},
    )
    assert resp.status_code == 200, resp.text
    row = _persisted(project.id)
    assert row.target_verified is False
    assert row.verification_token is None


@pytest.mark.parametrize(
    "change",
    [
        {"base_url": "https://app.example.com/v2"},
        {"api_base_url": "https://api.example.com/v2"},
        {"api_base_url": None},
        {"allowed_domains": ["example.com"]},
    ],
)
def test_effective_config_change_resets_verification(client, db, make_project, change):
    project = make_project()
    resp = client.patch(f"{PROJECTS}/{project.id}", headers=_headers(db, project), json=change)
    assert resp.status_code == 200, resp.text
    row = _persisted(project.id)
    assert row.target_verified is False
    assert row.verification_token is None
    for field, value in change.items():
        assert getattr(row, field) == value


@pytest.mark.parametrize(
    "change",
    [
        {"name": "Renamed"},
        {"environment_type": "qa"},
        {"base_url": "HTTPS://APP.example.com:443/"},
        {"api_base_url": "https://API.example.com/"},
        {"allowed_domains": ["API.example.com.", "app.example.com", "app.example.com"]},
    ],
)
def test_unrelated_or_cosmetic_updates_preserve_verification(client, db, make_project, change):
    project = make_project()
    resp = client.patch(f"{PROJECTS}/{project.id}", headers=_headers(db, project), json=change)
    assert resp.status_code == 200, resp.text
    row = _persisted(project.id)
    assert row.target_verified is True
    assert row.verification_token == "old-token"
    assert row.api_base_url is not None


@pytest.mark.parametrize(
    "change",
    [
        {"base_url": "ftp://app.example.com"},
        {"base_url": "https://app.example.com:port"},
        {"base_url": "https://evil.example.org"},
        {"base_url": "http://127.0.0.1", "allowed_domains": ["127.0.0.1"]},
        {"api_base_url": "http://169.254.169.254/latest"},
        {"api_base_url": "not-a-url"},
        {"allowed_domains": ["com"]},
        {"allowed_domains": ["app.example.com", "co.uk"]},
        {"allowed_domains": ["*.example.com"]},
        {"allowed_domains": []},
        # Stored base_url, then stored api_base_url, falls outside the new list.
        {"allowed_domains": ["api.example.com"]},
        {"allowed_domains": ["app.example.com"]},
    ],
)
def test_invalid_config_is_rejected_without_changes(client, db, make_project, change):
    project = make_project()
    before = _persisted(project.id)
    resp = client.patch(f"{PROJECTS}/{project.id}", headers=_headers(db, project), json=change)
    assert resp.status_code == 400, resp.text
    assert resp.json()["error"]["code"] == "TARGET_VALIDATION_ERROR"
    assert _persisted(project.id) == before


@pytest.mark.parametrize(
    "fields",
    [
        {"base_url": "http://10.0.0.1"},
        {"base_url": BASE, "api_base_url": "http://127.0.0.1:8000"},
        {"base_url": BASE, "api_base_url": "https://other.example.com"},
        {"base_url": BASE, "allowed_domains": ["com"]},
    ],
)
def test_create_rejects_invalid_config(client, fields):
    resp = client.post(PROJECTS, json={"name": "C11.5 invalid", **fields})
    assert resp.status_code == 400, resp.text


def test_config_change_overrides_concurrent_verification(db, make_project):
    project = make_project(target_verified=False, verification_token=None)
    assert project.target_verified is False  # loaded before the concurrent verification
    with SessionLocal() as other:
        other.get(Project, project.id).target_verified = True
        other.commit()

    _apply_target_config(project, ProjectUpdate(base_url="https://app.example.com/v2"))
    db.commit()
    assert _persisted(project.id).target_verified is False


# --- Verification enforcement ----------------------------------------------------------------


def test_verified_project_with_real_session_passes(db, make_project):
    _enforce(make_project(), db)


def test_unverified_project_is_rejected(db, make_project):
    with pytest.raises(ExecutionPolicyError) as exc:
        _enforce(make_project(target_verified=False), db)
    assert exc.value.code == "TARGET_NOT_VERIFIED"


def test_missing_or_invalid_sessions_fail_closed(make_project):
    project = make_project()
    broken = create_engine("mysql+pymysql://nobody:x@127.0.0.1:1/web_tester_test")  # nothing listens there
    for bad in [
        None, object(), MagicMock(), MagicMock(spec=Session), Session(), Session(bind=broken),
    ]:
        with pytest.raises(ExecutionPolicyError) as exc:
            _enforce(project, bad)
        assert exc.value.code == "VERIFICATION_DB_UNAVAILABLE"
        assert exc.value.project_id == project.id


def test_in_memory_claims_are_not_proof(db, make_project):
    unverified_id = make_project(target_verified=False).id
    claims = {"id": unverified_id, "target_verified": True, "allowed_domains": ["app.example.com"]}
    for fake in (Project(**claims), SimpleNamespace(**claims)):
        with pytest.raises(ExecutionPolicyError) as exc:
            _enforce(fake, db)
        assert exc.value.code == "TARGET_NOT_VERIFIED"
        with pytest.raises(ExecutionPolicyError) as exc:
            _enforce(fake, None)
        assert exc.value.code == "VERIFICATION_DB_UNAVAILABLE"


def test_missing_project_and_cross_project_reuse_are_rejected(db, make_project):
    verified, unverified = make_project(), make_project(target_verified=False)
    with pytest.raises(ExecutionPolicyError) as exc:
        _enforce(verified, db, expected_project_id=unverified.id)
    assert exc.value.code == "VERIFICATION_PROJECT_MISMATCH"
    with pytest.raises(ExecutionPolicyError) as exc:
        _enforce(None, db, expected_project_id=2**62)
    assert exc.value.code == "VERIFICATION_PROJECT_NOT_FOUND"
    with pytest.raises(ExecutionPolicyError) as exc:
        _enforce(None, db)
    assert exc.value.code == "VERIFICATION_PROJECT_NOT_FOUND"


def test_target_must_be_within_persisted_domains(db, make_project):
    project = make_project()
    with pytest.raises(ExecutionPolicyError) as exc:
        _enforce(project, db, target_url="https://other.example.org")
    assert exc.value.code == "TARGET_OUTSIDE_ALLOWED_DOMAINS"
    for missing in (None, "", "no-host"):
        with pytest.raises(ExecutionPolicyError) as exc:
            _enforce(project, db, target_url=missing)
        assert exc.value.code == "TARGET_URL_INVALID"

    legacy = make_project(allowed_domains=["com"])
    with pytest.raises(ExecutionPolicyError) as exc:
        _enforce(legacy, db)
    assert exc.value.code == "TARGET_OUTSIDE_ALLOWED_DOMAINS"


@pytest.mark.parametrize(
    ("revocation", "code"),
    [
        ({"target_verified": False}, "TARGET_NOT_VERIFIED"),
        ({"allowed_domains": ["api.example.com"]}, "TARGET_OUTSIDE_ALLOWED_DOMAINS"),
    ],
)
def test_stale_identity_map_and_snapshot_are_not_reused(db, make_project, revocation, code):
    project = make_project()
    _enforce(project, db)
    assert project.target_verified is True  # cached, with this transaction's snapshot open

    with SessionLocal() as other:
        row = other.get(Project, project.id)
        for field, value in revocation.items():
            setattr(row, field, value)
        other.commit()

    project.name = "pending edit"
    with pytest.raises(ExecutionPolicyError) as exc:
        _enforce(project, db)
    assert exc.value.code == code
    assert project.target_verified is True  # proves the decision did not come from the cache
    assert project.name == "pending edit"  # and pending changes were not discarded


def test_ssrf_validation_is_independent_of_verification(db, make_project):
    project = make_project(allowed_domains=["169.254.169.254"])
    url = "http://169.254.169.254/latest/meta-data/"
    _enforce(project, db, target_url=url)
    with pytest.raises(TargetValidationError):
        validate_target_url(url, allowed_domains=project.allowed_domains)


def test_verification_not_required_keeps_existing_behavior():
    enforce_verified_target(None, require_verified_target=False, db=None)


# --- Capabilities and worker -----------------------------------------------------------------


def _functional_case(capability_id: str, scope: str = "frontend") -> FunctionalTestCase:
    return FunctionalTestCase(
        test_case_id="C115-1",
        module="auth",
        feature="login",
        title="Login check",
        description="Verification test",
        priority="P1",
        severity="medium",
        test_type="security" if capability_id == "security_testing" else "positive",
        execution_scope=scope,
        steps=[
            TestStep(
                step_number=1, action="navigate", scope=scope, description="Open",
                target="/login", expected_outcome="Opens",
            )
        ],
        expected_results=[ExpectedResult(summary="Opens")],
        capability_id=capability_id,
    )


SCENARIOS = {
    "api_testing": {
        "test_case_id": "BE-1",
        "request": {"method": "GET", "path": "/login"},
        "assertions": {"expected_status_codes": [200]},
    },
    "form_testing": {
        "test_case_id": "FE-1",
        "target_route": "/login",
        "steps": [{"action": "navigate", "url": "/login"}],
    },
    "login_testing": _functional_case("login_testing").model_dump(mode="json"),
    "security_testing": _functional_case("security_testing").model_dump(mode="json"),
}


def _registry(session, executor) -> CapabilityRegistry:
    reg = CapabilityRegistry()
    for register in (
        register_api_testing_capability,
        register_form_testing_capability,
        register_login_testing_capability,
    ):
        register(reg, db=session, executor_factory=lambda _db: executor)
    register_security_testing_capability(
        reg,
        db=session,
        frontend_executor_factory=lambda _db: executor,
        api_executor_factory=lambda _db: executor,
    )
    return reg


@pytest.mark.parametrize("capability_id", sorted(SCENARIOS))
@pytest.mark.parametrize("has_db", [True, False])
def test_capabilities_reject_forged_verification(db, make_project, capability_id, has_db):
    project_id = make_project(target_verified=False).id
    forged = SimpleNamespace(
        id=project_id, owner_id=1, target_verified=True, environment_type="staging",
        base_url=BASE, api_base_url=BASE, allowed_domains=["app.example.com"],
    )
    flags = {
        "project": forged, "require_verified_target": True, "target_verified": True,
        "is_admin": True, "allow_local": True, "approval_status": "approved",
    }
    executor = MagicMock()
    cap = _registry(db if has_db else None, executor).get(capability_id)
    expected = "TARGET_NOT_VERIFIED" if has_db else "VERIFICATION_DB_UNAVAILABLE"

    with pytest.raises(ExecutionPolicyError) as exc:
        cap.execute(
            CapabilityExecutionInput(
                project_id=project_id,
                target_url=TARGET,
                scenario={**SCENARIOS[capability_id], "approval_status": "approved"},
                allow_local=True,
                options=flags,
            )
        )
    assert exc.value.code == expected
    assert executor.mock_calls == []

    result = cap.validate(
        [SCENARIOS[capability_id]],
        CapabilityDiscoveryResult(
            capability_id=capability_id,
            project_id=project_id,
            target_url=TARGET,
            discovered_artifacts={
                "endpoints": [{"method": "GET", "path": "/login"}],
                "pages": [{"route_path": "/login", "url": TARGET, "interactive_elements": {}}],
            },
            metadata=flags,
        ),
    )
    assert result.is_valid is False


def test_worker_rejects_config_changed_after_dispatch(client, db, make_project):
    project = make_project()
    case = TestCase(
        project_id=project.id,
        module_type="backend",
        title="Login endpoint",
        description="Login endpoint",
        category="functional",
        severity="medium",
        target_identifier="GET /login",
        is_destructive=False,
        structured_definition={**SCENARIOS["api_testing"], "test_case_id": "C115-1"},
        expected_result="200 OK",
        approval_status="approved",
        approved_by=project.owner_id,
        approved_at=utc_now(),
    )
    db.add(case)
    db.commit()

    functional_case = _functional_case("api_testing", scope="backend")
    executor = MagicMock()
    reg = _registry(db, executor)
    dispatched = CapabilityExecutionDispatcher(db, reg, enqueue_plan_fn=lambda jid: f"t-{jid}").dispatch(
        CapabilityExecutionDispatchRequest(
            project_id=project.id,
            user_id=project.owner_id,
            require_verified_target=True,
            plan=UnifiedTestPlan(
                plan_id=f"plan-{uuid.uuid4().hex[:8]}",
                project_id=project.id,
                target_url=TARGET,
                execution_engines_required=["backend"],
                test_cases=[functional_case],
                capability_items=[
                    CapabilityPlanItem(
                        capability_id="api_testing",
                        module_type="backend",
                        selection_reason="API",
                        functional_cases=[functional_case],
                        raw_scenarios=[{"test_case_db_id": case.id}],
                    )
                ],
            ),
        )
    )
    job_id = dispatched.dispatched_jobs[0].job_id

    resp = client.patch(
        f"{PROJECTS}/{project.id}",
        headers=_headers(db, project),
        json={"allowed_domains": ["example.com"]},
    )
    assert resp.status_code == 200, resp.text

    execute_capability_plan_job_sync(job_id, registry=reg)
    with SessionLocal() as fresh:
        job = fresh.get(BackgroundJob, job_id)
        assert job.status == "failed"
        assert "not verified" in (job.error_details or "")
    assert executor.mock_calls == []
