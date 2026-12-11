import logging
import threading
from datetime import timedelta
from typing import Any

from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.config import settings
from app.database.base import utc_now
from app.database.session import SessionLocal
from app.models.execution import TestRun
from app.models.job import BackgroundJob
from app.models.project import Project
from app.services.route_discovery import CrawlConfig, RouteDiscoveryService
from app.services.test_generator import TestGeneratorService
from app.workers.backend_worker import execute_backend_run_sync
from app.workers.celery_app import celery_app
from app.workers.frontend_worker import execute_frontend_run_sync

logger = logging.getLogger(__name__)


class _JobHeartbeat:
    """Periodic DB heartbeat updating BackgroundJob.updated_at while a worker executes."""

    def __init__(self, job_id: int, interval_s: int | None = None) -> None:
        self.job_id = job_id
        self.interval_s = max(1, int(interval_s or settings.JOB_HEARTBEAT_INTERVAL_S))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _beat_loop(self) -> None:
        while not self._stop.wait(self.interval_s):
            db = SessionLocal()
            try:
                job = db.query(BackgroundJob).filter(BackgroundJob.id == self.job_id).first()
                if job is None or job.status in ("completed", "failed", "cancelled"):
                    break
                job.updated_at = utc_now()
                db.commit()
            except Exception:
                db.rollback()
                logger.debug("Heartbeat update skipped for job %s", self.job_id, exc_info=True)
            finally:
                db.close()

    def __enter__(self) -> "_JobHeartbeat":
        self._thread = threading.Thread(target=self._beat_loop, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)


def reconcile_stale_jobs(
    db: Session,
    *,
    stale_after_s: int | None = None,
    project_id: int | None = None,
) -> int:
    """Mark jobs stuck in 'running' beyond stale_after_s without a heartbeat as failed."""
    timeout_s = max(1, int(stale_after_s if stale_after_s is not None else settings.STALE_JOB_TIMEOUT_S))
    cutoff = utc_now() - timedelta(seconds=timeout_s)
    query = db.query(BackgroundJob).filter(
        BackgroundJob.status == "running",
        BackgroundJob.updated_at < cutoff,
    )
    if project_id is not None:
        query = query.filter(BackgroundJob.project_id == project_id)

    stale_jobs = query.all()
    if not stale_jobs:
        return 0

    now = utc_now()
    for job in stale_jobs:
        job.status = "failed"
        job.current_step = "Worker heartbeat lost (stale job recovered)"
        job.error_details = (
            f"Job remained in 'running' state without worker heartbeat for >{timeout_s}s "
            "and was marked failed for crash recovery."
        )
        job.completed_at = now
        ref = job.result_reference or {}
        run_id = ref.get("run_id") if isinstance(ref, dict) else None
        if run_id:
            run = db.query(TestRun).filter(TestRun.id == run_id).first()
            if run is not None and run.status in ("queued", "running"):
                run.status = "failed"
                run.finished_at = now
    db.commit()
    return len(stale_jobs)


def _update_job_progress(job_id: int, percent: int, step: str) -> None:
    """Persist monotonic progress updates in an isolated DB session."""
    db = SessionLocal()
    try:
        job = db.query(BackgroundJob).filter(BackgroundJob.id == job_id).first()
        if job is None or job.status in ("completed", "failed", "cancelled"):
            return
        job.progress_percent = max(job.progress_percent, min(99, percent))
        job.current_step = step[:255]
        db.commit()
    finally:
        db.close()


def _is_job_cancelled(job_id: int) -> bool:
    db = SessionLocal()
    try:
        job = db.query(BackgroundJob).filter(BackgroundJob.id == job_id).first()
        return job is not None and job.status == "cancelled"
    finally:
        db.close()


def _mark_job_started(db, job_id: int) -> BackgroundJob | None:
    job = db.query(BackgroundJob).filter(BackgroundJob.id == job_id).first()
    if job is None or job.status in ("completed", "cancelled", "failed"):
        return None
    job.status = "running"
    job.started_at = job.started_at or utc_now()
    job.progress_percent = max(job.progress_percent, 5)
    job.current_step = "Starting worker"
    job.error_details = None
    db.commit()
    db.refresh(job)
    return job


def _mark_job_completed(db, job: BackgroundJob, result_ref: dict[str, Any], step: str) -> None:
    db.refresh(job)
    if job.status == "cancelled":
        job.completed_at = job.completed_at or utc_now()
        db.commit()
        return
    job.status = "completed"
    job.progress_percent = 100
    job.current_step = step[:255]
    job.result_reference = result_ref
    job.completed_at = utc_now()
    db.commit()


def _mark_job_failed(db, job_id: int, exc: Exception) -> None:
    db.rollback()
    job = db.query(BackgroundJob).filter(BackgroundJob.id == job_id).first()
    if job is None or job.status == "cancelled":
        return
    now = utc_now()
    job.status = "failed"
    job.current_step = "Failed"
    job.error_details = str(exc)
    job.completed_at = now
    ref = job.result_reference or {}
    run_id = ref.get("run_id") if isinstance(ref, dict) else None
    if run_id:
        run = db.query(TestRun).filter(TestRun.id == run_id).first()
        if run is not None and run.status in ("queued", "running"):
            run.status = "failed"
            run.finished_at = now
    db.commit()


def execute_crawl_job_sync(job_id: int) -> dict[str, Any]:
    db = SessionLocal()
    try:
        job = _mark_job_started(db, job_id)
        if job is None:
            return {"job_id": job_id, "skipped": True}
        project = db.query(Project).filter(Project.id == job.project_id).first()
        if project is None:
            raise ValueError(f"Project {job.project_id} not found.")

        req = job.request_payload or {}
        cfg = CrawlConfig(
            max_depth=int(req.get("max_depth", 2)),
            max_pages=int(req.get("max_pages", 20)),
            timeout_ms=int(req.get("timeout_ms", 15000)),
            browser=str(req.get("browser", "chromium")),
            viewport_width=int(req.get("viewport_width", 1280)),
            viewport_height=int(req.get("viewport_height", 720)),
            allow_local=settings.ALLOW_LOCAL_TARGETS,
        )
        with _JobHeartbeat(job_id):
            pages = RouteDiscoveryService(db).discover_project_pages(
                project=project,
                start_url=req.get("start_url"),
                config=cfg,
                progress_cb=lambda pct, step: _update_job_progress(job_id, pct, step),
                cancel_check=lambda: _is_job_cancelled(job_id),
            )
        result_ref = {"pages_discovered": len(pages), "page_ids": [p.id for p in pages]}
        _mark_job_completed(db, job, result_ref, f"Discovered {len(pages)} page(s)")
        return {"job_id": job_id, **result_ref}
    except Exception as exc:
        logger.exception("Crawl job %s failed", job_id)
        _mark_job_failed(db, job_id, exc)
        return {"job_id": job_id, "status": "failed", "error": str(exc)}
    finally:
        db.close()


def execute_generate_frontend_job_sync(job_id: int) -> dict[str, Any]:
    db = SessionLocal()
    try:
        job = _mark_job_started(db, job_id)
        if job is None:
            return {"job_id": job_id, "skipped": True}
        project = db.query(Project).filter(Project.id == job.project_id).first()
        if project is None:
            raise ValueError(f"Project {job.project_id} not found.")

        req = job.request_payload or {}
        with _JobHeartbeat(job_id):
            cases = TestGeneratorService(db).generate_frontend_tests(
                project,
                max_cases=int(req.get("max_cases", 10)),
                focus=req.get("focus"),
                progress_cb=lambda pct, step: _update_job_progress(job_id, pct, step),
            )
        result_ref = {
            "module_type": "frontend",
            "generated_count": len(cases),
            "test_case_ids": [c.id for c in cases],
        }
        _mark_job_completed(db, job, result_ref, f"Generated {len(cases)} frontend test case(s)")
        return {"job_id": job_id, **result_ref}
    except Exception as exc:
        logger.exception("Frontend generation job %s failed", job_id)
        _mark_job_failed(db, job_id, exc)
        return {"job_id": job_id, "status": "failed", "error": str(exc)}
    finally:
        db.close()


def execute_generate_backend_job_sync(job_id: int) -> dict[str, Any]:
    db = SessionLocal()
    try:
        job = _mark_job_started(db, job_id)
        if job is None:
            return {"job_id": job_id, "skipped": True}
        project = db.query(Project).filter(Project.id == job.project_id).first()
        if project is None:
            raise ValueError(f"Project {job.project_id} not found.")

        req = job.request_payload or {}
        with _JobHeartbeat(job_id):
            cases = TestGeneratorService(db).generate_backend_tests(
                project,
                max_cases=int(req.get("max_cases", 10)),
                focus=req.get("focus"),
                progress_cb=lambda pct, step: _update_job_progress(job_id, pct, step),
            )
        result_ref = {
            "module_type": "backend",
            "generated_count": len(cases),
            "test_case_ids": [c.id for c in cases],
        }
        _mark_job_completed(db, job, result_ref, f"Generated {len(cases)} backend test case(s)")
        return {"job_id": job_id, **result_ref}
    except Exception as exc:
        logger.exception("Backend generation job %s failed", job_id)
        _mark_job_failed(db, job_id, exc)
        return {"job_id": job_id, "status": "failed", "error": str(exc)}
    finally:
        db.close()


def execute_run_job_sync(
    job_id: int,
    run_id: int,
    test_case_ids: list[int],
    *,
    module_type: str,
    confirm_destructive: bool = False,
    allow_local: bool = False,
) -> dict[str, Any]:
    db = SessionLocal()
    try:
        job = _mark_job_started(db, job_id)
        if job is None:
            return {"job_id": job_id, "skipped": True}
        _update_job_progress(job_id, 25, f"Executing {len(test_case_ids)} {module_type} test(s)")
        with _JobHeartbeat(job_id):
            if module_type == "frontend":
                res = execute_frontend_run_sync(
                    run_id, test_case_ids, confirm_destructive=confirm_destructive, allow_local=allow_local
                )
            else:
                res = execute_backend_run_sync(
                    run_id, test_case_ids, confirm_destructive=confirm_destructive, allow_local=allow_local
                )
        result_ref = {"run_id": run_id, "module_type": module_type, "run_status": res.get("status")}
        _mark_job_completed(db, job, result_ref, f"Execution Run #{run_id} {res.get('status')}")
        return {"job_id": job_id, **result_ref}
    except Exception as exc:
        logger.exception("Execution job %s failed", job_id)
        _mark_job_failed(db, job_id, exc)
        return {"job_id": job_id, "status": "failed", "error": str(exc)}
    finally:
        db.close()


@celery_app.task(
    name="workers.crawl_website_job",
    autoretry_for=(OperationalError,),
    retry_backoff=True,
    max_retries=2,
)
def crawl_website_job_task(job_id: int) -> dict[str, Any]:
    return execute_crawl_job_sync(job_id)


@celery_app.task(
    name="workers.generate_frontend_tests_job",
    autoretry_for=(OperationalError,),
    retry_backoff=True,
    max_retries=2,
)
def generate_frontend_tests_job_task(job_id: int) -> dict[str, Any]:
    return execute_generate_frontend_job_sync(job_id)


@celery_app.task(
    name="workers.generate_backend_tests_job",
    autoretry_for=(OperationalError,),
    retry_backoff=True,
    max_retries=2,
)
def generate_backend_tests_job_task(job_id: int) -> dict[str, Any]:
    return execute_generate_backend_job_sync(job_id)


@celery_app.task(
    name="workers.run_frontend_tests_job",
    autoretry_for=(OperationalError,),
    retry_backoff=True,
    max_retries=1,
)
def run_frontend_tests_job_task(
    job_id: int,
    run_id: int,
    test_case_ids: list[int],
    confirm_destructive: bool = False,
    allow_local: bool = False,
) -> dict[str, Any]:
    return execute_run_job_sync(
        job_id,
        run_id,
        test_case_ids,
        module_type="frontend",
        confirm_destructive=confirm_destructive,
        allow_local=allow_local,
    )


@celery_app.task(
    name="workers.run_backend_tests_job",
    autoretry_for=(OperationalError,),
    retry_backoff=True,
    max_retries=1,
)
def run_backend_tests_job_task(
    job_id: int,
    run_id: int,
    test_case_ids: list[int],
    confirm_destructive: bool = False,
    allow_local: bool = False,
) -> dict[str, Any]:
    return execute_run_job_sync(
        job_id,
        run_id,
        test_case_ids,
        module_type="backend",
        confirm_destructive=confirm_destructive,
        allow_local=allow_local,
    )
