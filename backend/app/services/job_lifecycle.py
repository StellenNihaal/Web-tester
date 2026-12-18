"""State changes of background jobs and test runs that the API and the workers must agree on.

Both sides work on the same rows at the same time, so every change is a conditional UPDATE: a run is started
once, and a run or job that was cancelled or given up never becomes completed.
"""

import logging
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.database.base import utc_now
from app.database.session import SessionLocal
from app.models.execution import TestResult, TestRun
from app.models.job import BackgroundJob

logger = logging.getLogger(__name__)

ACTIVE = ("queued", "running")
QUEUE_UNAVAILABLE = "The job queue (Redis) is not available, so nothing was started. Start Redis and try again."


def claim_queued_run(db: Session, test_run: TestRun) -> bool:
    """Atomically take a queued run. False for a duplicate delivery, or if it was cancelled."""
    claimed = (
        db.query(TestRun)
        .filter(TestRun.id == test_run.id, TestRun.status == "queued")
        .update({"status": "running", "started_at": utc_now()}, synchronize_session=False)
    )
    db.commit()
    db.refresh(test_run)
    return bool(claimed)


def is_run_active(run_id: int) -> bool:
    """False once the run was cancelled or given up, so its remaining tests must not start."""
    with SessionLocal() as db:
        return db.query(TestRun.status).filter(TestRun.id == run_id).scalar() == "running"


def complete_run(db: Session, test_run: TestRun, *, passed: int, failed: int, errors: int) -> bool:
    """Store the counters, and complete the run unless it was cancelled or given up meanwhile."""
    test_run.passed_tests = passed
    test_run.failed_tests = failed
    test_run.error_tests = errors
    test_run.finished_at = utc_now()
    db.commit()
    completed = (
        db.query(TestRun)
        .filter(TestRun.id == test_run.id, TestRun.status == "running")
        .update({"status": "completed"}, synchronize_session=False)
    )
    db.commit()
    db.refresh(test_run)
    return bool(completed)


def fail_run(db: Session, run_id: int | None) -> None:
    """Mark an unfinished run as failed, counting the results it already has. The caller commits."""
    run = db.query(TestRun).filter(TestRun.id == run_id).first() if run_id else None
    if run is None or run.status not in ACTIVE:
        return
    statuses = [s for (s,) in db.query(TestResult.status).filter(TestResult.test_run_id == run.id)]
    if statuses:
        run.passed_tests = statuses.count("passed")
        run.failed_tests = statuses.count("failed")
        run.error_tests = statuses.count("error")
    run.status = "failed"
    run.finished_at = utc_now()


def run_id_of(job: BackgroundJob) -> int | None:
    reference = job.result_reference
    return reference.get("run_id") if isinstance(reference, dict) else None


def cancel_execution(db: Session, *, job: BackgroundJob | None = None, run: TestRun | None = None) -> None:
    """Cancel a job together with its run, given either of them. Finished ones stay as they are."""
    if job is None and run is not None:
        active = db.query(BackgroundJob).filter(
            BackgroundJob.project_id == run.project_id, BackgroundJob.status.in_(ACTIVE)
        )
        job = next((j for j in active if run_id_of(j) == run.id), None)
    now = utc_now()
    run_id = run.id if run is not None else run_id_of(job) if job is not None else None
    if job is not None:
        cancelled = (
            db.query(BackgroundJob)
            .filter(BackgroundJob.id == job.id, BackgroundJob.status.in_(ACTIVE))
            .update(
                {"status": "cancelled", "current_step": "Cancelled by user", "completed_at": now},
                synchronize_session=False,
            )
        )
        if not cancelled:
            return
    if run_id:
        db.query(TestRun).filter(TestRun.id == run_id, TestRun.status.in_(ACTIVE)).update(
            {"status": "cancelled", "finished_at": now}, synchronize_session=False
        )


def publish(db: Session, task: Any, *args: Any, job: BackgroundJob | None = None, run: TestRun | None = None) -> None:
    """Send a stored job and/or run to the workers.

    If that fails, both are marked as failed, so they do not stay queued forever and block the same request.
    """
    try:
        task_id = task.delay(*args).id
    except Exception as exc:
        # The reason can contain the Redis address, so it goes to the log only.
        logger.warning("Could not publish %s", getattr(task, "name", "task"), exc_info=True)
        now = utc_now()
        if job is not None:
            db.query(BackgroundJob).filter(BackgroundJob.id == job.id, BackgroundJob.status == "queued").update(
                {
                    "status": "failed", "current_step": "Could not be queued", "error_details": QUEUE_UNAVAILABLE,
                    "completed_at": now,
                },
                synchronize_session=False,
            )
        if run is not None:
            db.query(TestRun).filter(TestRun.id == run.id, TestRun.status == "queued").update(
                {"status": "failed", "finished_at": now}, synchronize_session=False
            )
        db.commit()
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=QUEUE_UNAVAILABLE) from exc
    for row in (job, run):
        if row is not None:
            row.celery_task_id = task_id
    db.commit()
