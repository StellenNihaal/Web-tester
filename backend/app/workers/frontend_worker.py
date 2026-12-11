from app.automation.frontend_executor import FrontendExecutor
from app.database.session import SessionLocal
from app.models.auth_profile import AuthProfile
from app.models.execution import TestRun
from app.models.project import Project
from app.models.test_case import TestCase
from app.workers.celery_app import celery_app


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
        project = db.query(Project).filter(Project.id == test_run.project_id).first()
        assert project is not None

        auth_profile = None
        if test_run.auth_profile_id:
            auth_profile = (
                db.query(AuthProfile)
                .filter(AuthProfile.id == test_run.auth_profile_id)
                .first()
            )

        cases = (
            db.query(TestCase)
            .filter(TestCase.id.in_(test_case_ids), TestCase.module_type == "frontend")
            .all()
        )
        by_id = {c.id: c for c in cases}
        ordered = [by_id[cid] for cid in test_case_ids if cid in by_id]

        executor = FrontendExecutor(db)
        completed = executor.execute_run(
            test_run,
            project,
            ordered,
            auth_profile=auth_profile,
            confirm_destructive=confirm_destructive,
            allow_local=allow_local,
        )
        return {"run_id": completed.id, "status": completed.status}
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
