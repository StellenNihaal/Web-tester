import logging

from app.automation.auth_manager import AuthManager, find_project_profile
from app.automation.frontend_executor import FrontendExecutor
from app.database.session import SessionLocal
from app.models.auth_profile import AuthProfile
from app.models.execution import TestRun
from app.models.project import Project
from app.models.test_case import TestCase
from app.services.ai_models import with_model_of
from app.services.job_lifecycle import claim_queued_run, fail_run, is_run_active
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


def _prepare_session(db, test_run: TestRun, project: Project, cases: list[TestCase], allow_local: bool):
    """The login for this run: the chosen one, or the project's own if a generated test needs one."""
    profile = None
    if test_run.auth_profile_id:
        profile = db.query(AuthProfile).filter(AuthProfile.id == test_run.auth_profile_id).first()
    definitions = [c.structured_definition or {} for c in cases]
    declared = [d for d in definitions if d.get("session")]  # older tests keep running exactly as before
    if profile is None and any(d["session"] == "authenticated" or "{{AUTH_" in str(d.get("steps")) for d in declared):
        profile = find_project_profile(db, project.id)
        if profile is not None:
            test_run.auth_profile_id = profile.id
            db.commit()
    if profile is not None and any(d["session"] == "authenticated" for d in declared):
        manager = AuthManager(db)
        result = manager.ensure_frontend_session(profile, project, allow_local=allow_local)
        if not result.success:
            # Without a session these tests are reported as blocked, not as failures of the website.
            logger.warning("Login for run %s failed: %s", test_run.id, result.message)
            manager.delete_storage_state(profile)
            profile.storage_state_path = None
            db.commit()
    return profile


@with_model_of(TestRun)
def execute_frontend_run_sync(
    run_id: int,
    test_case_ids: list[int],
    *,
    confirm_destructive: bool = False,
    allow_local: bool = False,
) -> dict:
    """Execute a queued frontend TestRun inside an isolated DB session."""
    db = SessionLocal()
    try:
        test_run = db.query(TestRun).filter(TestRun.id == run_id).first()
        if test_run is None:
            raise ValueError(f"TestRun {run_id} not found.")
        if not claim_queued_run(db, test_run):
            return {"run_id": run_id, "status": test_run.status, "skipped": True}
        project = db.query(Project).filter(Project.id == test_run.project_id).first()
        assert project is not None

        cases = (
            db.query(TestCase)
            .filter(TestCase.id.in_(test_case_ids), TestCase.module_type == "frontend")
            .all()
        )
        by_id = {c.id: c for c in cases}
        ordered = [by_id[cid] for cid in test_case_ids if cid in by_id]

        auth_profile = _prepare_session(db, test_run, project, ordered, allow_local)
        executor = FrontendExecutor(db)
        completed = executor.execute_run(
            test_run,
            project,
            ordered,
            auth_profile=auth_profile,
            confirm_destructive=confirm_destructive,
            allow_local=allow_local,
            should_continue=lambda: is_run_active(run_id),
        )
        return {"run_id": completed.id, "status": completed.status}
    except Exception:
        db.rollback()
        fail_run(db, run_id)
        db.commit()
        raise
    finally:
        db.close()


@celery_app.task(name="workers.run_frontend_tests")
def run_frontend_tests_task(
    run_id: int,
    test_case_ids: list[int],
    confirm_destructive: bool = False,
    allow_local: bool = False,
) -> dict:
    return execute_frontend_run_sync(
        run_id,
        test_case_ids,
        confirm_destructive=confirm_destructive,
        allow_local=allow_local,
    )
