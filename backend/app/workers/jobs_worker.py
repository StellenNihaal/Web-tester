import copy
import logging
import threading
from datetime import timedelta
from typing import Any

from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.config import settings
from app.database.base import utc_now
from app.database.session import SessionLocal
from app.models.execution import TestResult, TestRun
from app.models.test_case import TestCase
from app.models.job import BackgroundJob
from app.models.project import Project
from app.services.chat_agent import job_has_ended
from app.services.auth_preparation import AuthOutcome, AuthPreparationService
from app.services.api_discovery import ApiDiscoveryService
from app.services.code_analyzer import CodeAnalysisService
from app.services.devices import size_of
from app.services.job_lifecycle import fail_run, run_id_of
from app.services.live_view import prepare as prepare_live_view
from app.services.live_view import recording as record_live_view
from app.services.route_discovery import CrawlConfig, RouteDiscoveryService
from app.services.seo_checker import SeoCheckService
from app.services.test_generator import TestGeneratorService
from app.services.ai_models import with_model_of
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
    """Mark jobs as failed that are 'running' without a heartbeat, or 'queued' but never published, for stale_after_s."""
    from sqlalchemy import and_, or_
    from sqlalchemy.orm.attributes import flag_modified

    timeout_s = max(1, int(stale_after_s if stale_after_s is not None else settings.STALE_JOB_TIMEOUT_S))
    cutoff = utc_now() - timedelta(seconds=timeout_s)
    query = db.query(BackgroundJob).filter(
        or_(
            and_(BackgroundJob.status == "running", BackgroundJob.updated_at < cutoff),
            and_(
                BackgroundJob.status == "queued",
                BackgroundJob.celery_task_id.is_(None),
                BackgroundJob.updated_at < cutoff,
            ),
        )
    )
    if project_id is not None:
        query = query.filter(BackgroundJob.project_id == project_id)

    stale_ids = [job.id for job in query]
    if not stale_ids:
        return 0
    # Checked again under a lock: a worker may have finished one of them in the meantime.
    stale_jobs = query.filter(BackgroundJob.id.in_(stale_ids)).populate_existing().with_for_update().all()

    now = utc_now()
    for job in stale_jobs:
        was_queued_undispatched = job.status == "queued"
        job.status = "failed"
        job.current_step = (
            "Celery dispatch lost before execution"
            if was_queued_undispatched
            else "Worker heartbeat lost (stale job recovered)"
        )
        job.error_details = (
            f"{'Auto Signup job' if job.job_type == 'auto_signup' else 'Job'} remained in 'queued' without Celery task_id for >{timeout_s}s."
            if was_queued_undispatched
            else (
                f"Job remained in 'running' state without worker heartbeat for >{timeout_s}s "
                "and was marked failed for crash recovery."
            )
        )
        job.completed_at = now
        ref = job.result_reference or {}
        if job.job_type == "auto_signup" and isinstance(ref, dict):
            updated_ref = copy.deepcopy(ref)
            checkpoints = dict(updated_ref.get("scenario_checkpoints") or {})
            has_completed = False
            for sid, cp in list(checkpoints.items()):
                if not isinstance(cp, dict):
                    continue
                if cp.get("state") == "submission_attempted":
                    checkpoints[sid] = {
                        **cp,
                        "state": "inconclusive_crash_recovery",
                        "recovery_required": True,
                        "functional_outcome": "INCONCLUSIVE",
                        "outcome_classification": "INCONCLUSIVE",
                        "error_details": "Stale worker crash after submission attempt; automatic resubmission blocked.",
                    }
                elif cp.get("state") == "execution_started":
                    checkpoints[sid] = {
                        **cp,
                        "state": "execution_failed_before_submit",
                        "submission_attempted": False,
                        "functional_outcome": "INCONCLUSIVE",
                        "outcome_classification": "INCONCLUSIVE",
                        "error_details": "Stale worker crash before form submission.",
                    }
                elif cp.get("state") == "completed":
                    has_completed = True
            updated_ref["scenario_checkpoints"] = checkpoints
            if was_queued_undispatched:
                updated_ref["dispatch_state"] = "dispatch_timeout"
            updated_ref["batch_status"] = "PARTIALLY_COMPLETED" if has_completed else "FAILED"
            job.result_reference = updated_ref
            flag_modified(job, "result_reference")
        fail_run(db, run_id_of(job))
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


def run_progress(done: int, total: int) -> int:
    """The job's percent while a run goes on: 5 when it starts (browser and login), 99 when every test has ended."""
    return 5 + int(94 * min(done, total) / max(total, 1))


def _short_title(title: str | None) -> str:
    text = " ".join(str(title or "").split())
    if text.startswith("[") and "]" in text:
        text = text.split("]", 1)[1].strip()  # "[FE-040] Create a role" -> "Create a role"
    return text if len(text) <= 90 else text[:89].rstrip() + "…"


class _RunProgress:
    """While a run goes on, counts its finished tests every few seconds and shows them as the job's progress:
    "3 of 10 test(s) finished · now: Create campaign…". Each test's result is saved as soon as it ends."""

    def __init__(self, job_id: int, run_id: int, test_case_ids: list[int], interval_s: float = 2.0) -> None:
        self.job_id, self.run_id, self.ids = job_id, run_id, list(test_case_ids)
        self.interval_s = interval_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def update(self) -> None:
        with SessionLocal() as db:
            finished = {
                cid for (cid,) in db.query(TestResult.test_case_id).filter(TestResult.test_run_id == self.run_id).all()
            }
            done = sum(1 for cid in self.ids if cid in finished)
            total = len(self.ids)
            step = f"{done} of {total} test(s) finished"
            current = next((cid for cid in self.ids if cid not in finished), None)
            if current is not None:
                title = db.query(TestCase.title).filter(TestCase.id == current).scalar()
                step += f" · now: {_short_title(title)}"
        _update_job_progress(self.job_id, run_progress(done, total), step)

    def _loop(self) -> None:
        while not self._stop.wait(self.interval_s):
            try:
                self.update()
            except Exception:
                logger.debug("Progress update skipped for job %s", self.job_id, exc_info=True)

    def __enter__(self) -> "_RunProgress":
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)


def _is_job_cancelled(job_id: int) -> bool:
    db = SessionLocal()
    try:
        job = db.query(BackgroundJob).filter(BackgroundJob.id == job_id).first()
        return job is not None and job.status == "cancelled"
    finally:
        db.close()


def _was_job_given_up(job_id: int) -> bool:
    """True if the job was marked failed while this worker still had it, for example after the computer slept."""
    with SessionLocal() as db:
        return db.query(BackgroundJob.status).filter(BackgroundJob.id == job_id).scalar() == "failed"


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


def _claim_queued_job(db, job_id: int) -> BackgroundJob | None:
    """Atomically take a queued job, so a redelivered or duplicate message cannot run it twice.

    A job whose worker died stays 'running' until reconcile_stale_jobs() marks it failed.
    """
    claimed = (
        db.query(BackgroundJob)
        .filter(BackgroundJob.id == job_id, BackgroundJob.status == "queued")
        .update({BackgroundJob.status: "running"}, synchronize_session=False)
    )
    db.commit()
    return _mark_job_started(db, job_id) if claimed else None


def _mark_job_completed(db, job: BackgroundJob, result_ref: dict[str, Any], step: str) -> None:
    """Complete a running job. One that was cancelled or marked failed in the meantime stays that way."""
    completed = (
        db.query(BackgroundJob)
        .filter(BackgroundJob.id == job.id, BackgroundJob.status == "running")
        .update(
            {
                "status": "completed",
                "progress_percent": 100,
                "current_step": step[:255],
                "result_reference": result_ref,
                "completed_at": utc_now(),
            },
            synchronize_session=False,
        )
    )
    db.commit()
    db.refresh(job)
    if not completed:
        logger.warning("Job %s was already %s when its work ended", job.id, job.status)
    job_has_ended(job.id)


def _mark_job_failed(db, job_id: int, exc: Exception) -> None:
    db.rollback()
    job = db.query(BackgroundJob).filter(BackgroundJob.id == job_id).first()
    if job is None or job.status in ("completed", "failed", "cancelled"):
        return
    job.status = "failed"
    job.current_step = "Failed"
    job.error_details = str(exc)
    job.completed_at = utc_now()
    fail_run(db, run_id_of(job))
    db.commit()
    job_has_ended(job_id)


def _queue_after_crawl(db: Session, crawl_job: BackgroundJob, job_type: str, payload: dict[str, Any]) -> int:
    """Continue with test generation or an SEO check. Tests run after that only when the project's owner switched
    "Run new tests by themselves" on, see app/services/auto_run.py."""
    task = {
        "frontend_test_generation": generate_frontend_tests_job_task,
        "backend_test_generation": generate_backend_tests_job_task,  # after a code analysis
        "seo_check": seo_check_job_task,
    }[job_type]
    job = BackgroundJob(
        project_id=crawl_job.project_id,
        user_id=crawl_job.user_id,
        job_type=job_type,
        status="queued",
        progress_percent=0,
        current_step="Queued",
        request_payload=payload,
        idempotency_key=f"{job_type}-after-crawl-{crawl_job.id}",
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    try:
        job.celery_task_id = task.delay(job.id).id
        db.commit()
    except Exception as exc:  # the crawl itself succeeded, so only the follow-up is marked as failed
        logger.warning("Could not queue %s after crawl job %s", job_type, crawl_job.id, exc_info=True)
        _mark_job_failed(db, job.id, exc)
    return job.id


def execute_crawl_job_sync(job_id: int) -> dict[str, Any]:
    db = SessionLocal()
    try:
        job = _claim_queued_job(db, job_id)
        if job is None:
            return {"job_id": job_id, "skipped": True}
        project = db.query(Project).filter(Project.id == job.project_id).first()
        if project is None:
            raise ValueError(f"Project {job.project_id} not found.")

        req = job.request_payload or {}
        width, height = size_of(project)
        options: dict[str, Any] = {
            "browser": str(req.get("browser", "chromium")),
            "viewport_width": int(req.get("viewport_width") or width),
            "viewport_height": int(req.get("viewport_height") or height),
            "allow_local": settings.ALLOW_LOCAL_TARGETS,
            "live_view": prepare_live_view(job_id) if req.get("live_view") else None,
        }
        if req.get("auto_limits"):
            cfg = CrawlConfig.automatic(**options)
        else:
            max_pages = int(req.get("max_pages", 20))
            cfg = CrawlConfig(
                max_depth=int(req.get("max_depth", 2)),
                max_pages=max_pages,
                timeout_ms=int(req.get("timeout_ms", 15000)),
                max_duration_s=max(180, min(max_pages * 8, 1200)),  # a signed-in page takes several seconds
                **options,
            )
        auth: AuthOutcome | None = None
        with _JobHeartbeat(job_id):
            if req.get("auth_mode", "none") == "auto":
                auth = AuthPreparationService(db, allow_local=cfg.allow_local, timeout_ms=cfg.timeout_ms).prepare(
                    project,
                    start_url=req.get("start_url"),
                    auth_profile_id=req.get("auth_profile_id"),
                    confirm_production_signup=bool(req.get("confirm_production_signup")),
                    user_id=job.user_id,
                    progress_cb=lambda pct, step: _update_job_progress(job_id, pct, step),
                )
                if auth.authenticated:
                    cfg.auth_profile_id = auth.auth_profile_id
                    cfg.signed_in_start_url = auth.landing_url or project.base_url
            crawler = RouteDiscoveryService(db)
            pages = crawler.discover_project_pages(
                project=project,
                start_url=req.get("start_url"),
                config=cfg,
                progress_cb=lambda pct, step: _update_job_progress(job_id, pct, step),
                cancel_check=lambda: _is_job_cancelled(job_id),
            )
        result_ref: dict[str, Any] = {"pages_discovered": len(pages), "page_ids": [p.id for p in pages]}
        if pages:
            result_ref["crawl_batch_id"] = pages[0].crawl_batch_id
        result_ref["pages_left"] = crawler.pages_left
        step = f"Discovered {len(pages)} page(s)"
        if auth is not None:
            signed_in_pages = sum((p.interactive_elements or {}).get("access") == "authenticated" for p in pages)
            result_ref["authentication"] = {**auth.to_dict(), "signed_in_pages": signed_in_pages}
            step += f", {signed_in_pages} of them signed in" if auth.authenticated else ", public pages only"
        if crawler.pages_left:
            step += ". The limit was reached, so the site has more pages"
        if pages and not _is_job_cancelled(job_id):
            batch = {"crawl_batch_id": pages[0].crawl_batch_id}
            if req.get("generate_tests"):
                result_ref["generation_job_id"] = _queue_after_crawl(
                    db, job, "frontend_test_generation", {"cover_all_pages": True, **batch}
                )
            if req.get("check_seo"):
                result_ref["seo_job_id"] = _queue_after_crawl(
                    db, job, "seo_check", {**batch, "suggest_texts": bool(req.get("suggest_texts"))}
                )
        _mark_job_completed(db, job, result_ref, step)
        return {"job_id": job_id, **result_ref}
    except Exception as exc:
        logger.exception("Crawl job %s failed", job_id)
        _mark_job_failed(db, job_id, exc)
        return {"job_id": job_id, "status": "failed", "error": str(exc)}
    finally:
        db.close()


def execute_api_capture_job_sync(job_id: int) -> dict[str, Any]:
    db = SessionLocal()
    try:
        job = _claim_queued_job(db, job_id)
        if job is None:
            return {"job_id": job_id, "skipped": True}
        project = db.query(Project).filter(Project.id == job.project_id).first()
        if project is None:
            raise ValueError(f"Project {job.project_id} not found.")
        with _JobHeartbeat(job_id):
            endpoints = ApiDiscoveryService(db).capture_browser_network(
                project,
                **(job.request_payload or {}),
                allow_local=settings.ALLOW_LOCAL_TARGETS,
                progress_cb=lambda pct, step: _update_job_progress(job_id, pct, step),
                cancel_check=lambda: _is_job_cancelled(job_id),
            )
        result_ref = {"module_type": "backend", "endpoints_discovered": len(endpoints)}
        _mark_job_completed(db, job, result_ref, f"Found {len(endpoints)} API(s)")
        return {"job_id": job_id, **result_ref}
    except Exception as exc:
        logger.exception("API capture job %s failed", job_id)
        _mark_job_failed(db, job_id, exc)
        return {"job_id": job_id, "status": "failed", "error": str(exc)}
    finally:
        db.close()


@with_model_of(BackgroundJob)
def execute_seo_check_job_sync(job_id: int) -> dict[str, Any]:
    db = SessionLocal()
    try:
        job = _claim_queued_job(db, job_id)
        if job is None:
            return {"job_id": job_id, "skipped": True}
        project = db.query(Project).filter(Project.id == job.project_id).first()
        if project is None:
            raise ValueError(f"Project {job.project_id} not found.")
        with _JobHeartbeat(job_id):
            report = SeoCheckService(db).run(
                project,
                **(job.request_payload or {}),
                progress_cb=lambda pct, step: _update_job_progress(job_id, pct, step),
                cancel_check=lambda: _is_job_cancelled(job_id),
            )
        if report is None:
            return {"job_id": job_id, "status": "cancelled"}
        problems = report.high_count + report.medium_count + report.low_count
        result_ref = {"module_type": "seo", "seo_report_id": report.id, "score": report.score}
        _mark_job_completed(
            db, job, result_ref, f"Score {report.score} of 100, {problems} kind(s) of problems on {report.pages_checked} page(s)"
        )
        return {"job_id": job_id, **result_ref}
    except Exception as exc:
        logger.exception("SEO check job %s failed", job_id)
        _mark_job_failed(db, job_id, exc)
        return {"job_id": job_id, "status": "failed", "error": str(exc)}
    finally:
        db.close()


@with_model_of(BackgroundJob)
def execute_code_analysis_job_sync(job_id: int) -> dict[str, Any]:
    db = SessionLocal()
    try:
        job = _claim_queued_job(db, job_id)
        if job is None:
            return {"job_id": job_id, "skipped": True}
        project = db.query(Project).filter(Project.id == job.project_id).first()
        if project is None:
            raise ValueError(f"Project {job.project_id} not found.")
        req = job.request_payload or {}
        with _JobHeartbeat(job_id):
            analysis = CodeAnalysisService(db).run(
                project,
                **req,
                progress_cb=lambda pct, step: _update_job_progress(job_id, pct, step),
                cancel_check=lambda: _is_job_cancelled(job_id),
            )
        if analysis is None:
            return {"job_id": job_id, "status": "cancelled"}
        problems = analysis.critical_count + analysis.high_count + analysis.medium_count + analysis.low_count
        result_ref: dict[str, Any] = {"module_type": "code", "code_analysis_id": analysis.id}
        step = f"{problems} possible problem(s) in {analysis.files_checked} file(s), {analysis.endpoint_count} API endpoint(s) found"
        if req.get("generate_tests") and analysis.endpoint_count and not _is_job_cancelled(job_id):
            result_ref["generation_job_id"] = _queue_after_crawl(
                db, job, "backend_test_generation", {"max_cases": int(req.get("max_cases") or 15)}
            )
        elif req.get("generate_tests"):
            step += ". No tests were written, because the code shows no API endpoint"
        _mark_job_completed(db, job, result_ref, step)
        return {"job_id": job_id, **result_ref}
    except Exception as exc:
        logger.exception("Code analysis job %s failed", job_id)
        _mark_job_failed(db, job_id, exc)
        return {"job_id": job_id, "status": "failed", "error": str(exc)}
    finally:
        db.close()


def _auto_run_new_tests(db: Session, project: Project, job: BackgroundJob, cases: list, module_type: str) -> tuple[dict[str, Any], str]:
    """Start the most critical new tests and the ones that change data, when the project's owner switched that on.

    The tests were written all the same, so a failure here is only noted.
    """
    db.refresh(project)  # the switch may have been changed while the tests were written
    if not project.auto_run_new_tests or not cases or _is_job_cancelled(job.id):
        return {}, ""
    from app.services.auto_run import start_auto_run

    try:
        started = start_auto_run(db, project, cases, user_id=job.user_id, module_type=module_type)
    except Exception as exc:
        db.rollback()
        logger.warning("Could not run the new tests of job %s by themselves", job.id, exc_info=True)
        return {"auto_run": {"error": str(exc)[:300]}}, ". They could not be started by themselves; use Execute"
    if started is None:
        return {"auto_run": {"test_count": 0}}, ". None is critical, high or changes data, so none started by itself"
    return {"auto_run": started}, f". {started['test_count']} critical or data-changing test(s) started by themselves"


@with_model_of(BackgroundJob)
def execute_generate_frontend_job_sync(job_id: int) -> dict[str, Any]:
    db = SessionLocal()
    try:
        job = _claim_queued_job(db, job_id)
        if job is None:
            return {"job_id": job_id, "skipped": True}
        project = db.query(Project).filter(Project.id == job.project_id).first()
        if project is None:
            raise ValueError(f"Project {job.project_id} not found.")

        req = job.request_payload or {}
        with _JobHeartbeat(job_id):
            generator = TestGeneratorService(db, job_id=job_id)
            cases = generator.generate_frontend_tests(
                project,
                max_cases=int(req.get("max_cases", 10)),
                cover_all_pages=bool(req.get("cover_all_pages")),
                crawl_batch_id=req.get("crawl_batch_id"),
                focus=req.get("focus"),
                progress_cb=lambda pct, step: _update_job_progress(job_id, pct, step),
            )
        result_ref = {
            "module_type": "frontend",
            "generated_count": len(cases),
            "test_case_ids": [c.id for c in cases],
        }
        step = f"Generated {len(cases)} frontend test case(s)"
        if generator.generation_note:
            result_ref["note"] = generator.generation_note
            if generator.generation_problem:
                result_ref["problem"] = generator.generation_problem
            step += f". {generator.generation_note}"
        auto, said = _auto_run_new_tests(db, project, job, cases, "frontend")
        result_ref.update(auto)
        _mark_job_completed(db, job, result_ref, step + said)
        return {"job_id": job_id, **result_ref}
    except Exception as exc:
        logger.exception("Frontend generation job %s failed", job_id)
        _mark_job_failed(db, job_id, exc)
        return {"job_id": job_id, "status": "failed", "error": str(exc)}
    finally:
        db.close()


@with_model_of(BackgroundJob)
def execute_generate_backend_job_sync(job_id: int) -> dict[str, Any]:
    db = SessionLocal()
    try:
        job = _claim_queued_job(db, job_id)
        if job is None:
            return {"job_id": job_id, "skipped": True}
        project = db.query(Project).filter(Project.id == job.project_id).first()
        if project is None:
            raise ValueError(f"Project {job.project_id} not found.")

        req = job.request_payload or {}
        with _JobHeartbeat(job_id):
            cases = TestGeneratorService(db, job_id=job_id).generate_backend_tests(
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
        auto, said = _auto_run_new_tests(db, project, job, cases, "backend")
        result_ref.update(auto)
        _mark_job_completed(db, job, result_ref, f"Generated {len(cases)} backend test case(s){said}")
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
        job = _claim_queued_job(db, job_id)
        if job is None:
            return {"job_id": job_id, "skipped": True}
        _update_job_progress(job_id, run_progress(0, len(test_case_ids)), f"Starting {len(test_case_ids)} test(s): opening the browser and signing in")
        with _JobHeartbeat(job_id), _RunProgress(job_id, run_id, test_case_ids), record_live_view(job_id):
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
    # Up to 8 minutes as a visitor, 35 signed in, and 8 for the check which pages need the login.
    # Keep this below one hour: after that Redis hands an unfinished job out a second time.
    soft_time_limit=3300,
    time_limit=3480,
    autoretry_for=(OperationalError,),
    retry_backoff=True,
    max_retries=2,
)
def crawl_website_job_task(job_id: int) -> dict[str, Any]:
    return execute_crawl_job_sync(job_id)


@celery_app.task(
    name="workers.api_capture_job",
    autoretry_for=(OperationalError,),
    retry_backoff=True,
    max_retries=2,
)
def api_capture_job_task(job_id: int) -> dict[str, Any]:
    return execute_api_capture_job_sync(job_id)


@celery_app.task(
    name="workers.seo_check_job",
    # See PAGES_TIME_S and LINKS_TIME_S in seo_checker.py.
    soft_time_limit=3300,
    time_limit=3480,
    autoretry_for=(OperationalError,),
    retry_backoff=True,
    max_retries=2,
)
def seo_check_job_task(job_id: int) -> dict[str, Any]:
    return execute_seo_check_job_sync(job_id)


@celery_app.task(
    name="workers.code_analysis_job",
    soft_time_limit=1200,  # one AI request, which can be tried again and then go to the second AI service
    time_limit=1260,
    autoretry_for=(OperationalError,),
    retry_backoff=True,
    max_retries=2,
)
def code_analysis_job_task(job_id: int) -> dict[str, Any]:
    return execute_code_analysis_job_sync(job_id)


@celery_app.task(
    name="workers.generate_frontend_tests_job",
    # One AI request per group of pages, each taking up to some minutes.
    soft_time_limit=3300,
    time_limit=3480,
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
    # Many tests with videos, steps that are waited for, and one AI answer per test.
    soft_time_limit=3300,
    time_limit=3480,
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


@with_model_of(BackgroundJob)
def execute_auto_signup_batch_job_sync(job_id: int) -> dict[str, Any]:
    from app.services.auto_signup_batch_service import AutoSignupBatchService

    db = SessionLocal()
    try:
        return AutoSignupBatchService(db).execute_batch_job(job_id)
    except Exception as exc:
        _mark_job_failed(db, job_id, exc)
        raise
    finally:
        db.close()


@celery_app.task(
    name="workers.auto_signup_batch_job",
    max_retries=0,
)
def auto_signup_batch_job_task(job_id: int) -> dict[str, Any]:
    return execute_auto_signup_batch_job_sync(job_id)


def _default_capability_registry(db) -> Any:
    from app.testing_library.capabilities import (
        register_api_testing_capability,
        register_form_testing_capability,
        register_login_testing_capability,
        register_security_testing_capability,
    )
    from app.testing_library.registry import CapabilityRegistry

    reg = CapabilityRegistry()
    register_api_testing_capability(reg, db=db)
    register_form_testing_capability(reg, db=db)
    register_login_testing_capability(reg, db=db)
    register_security_testing_capability(reg, db=db)
    return reg


def _finalize_capability_test_run(
    db,
    test_run: TestRun,
    *,
    cancelled: bool,
    case_errors: list[str],
    given_up: bool = False,
) -> str | None:
    """Aggregate authoritative TestResult counts and finalize TestRun once."""
    from app.models.execution import TestResult
    from app.security.redaction import redact_sensitive_data
    from app.services.report_generator import ReportGeneratorService

    db.commit()
    db.refresh(test_run)
    persisted_results = (
        db.query(TestResult)
        .filter(TestResult.test_run_id == test_run.id)
        .all()
    )
    total = len(persisted_results)
    passed = sum(1 for r in persisted_results if r.status == "passed")
    failed = sum(1 for r in persisted_results if r.status == "failed")
    errors = sum(1 for r in persisted_results if r.status not in ("passed", "failed", "skipped"))

    test_run.total_tests = total
    test_run.passed_tests = passed
    test_run.failed_tests = failed
    test_run.error_tests = errors
    test_run.finished_at = utc_now()
    if cancelled:
        test_run.status = "cancelled"
    elif case_errors or given_up:
        test_run.status = "failed"
    else:
        test_run.status = "completed"
    db.commit()
    db.commit()
    db.refresh(test_run)

    report_warning: str | None = None
    if not cancelled and not given_up and total > 0:
        try:
            ReportGeneratorService(db).generate_for_run(test_run)
        except Exception as rep_exc:
            db.rollback()
            report_warning = str(redact_sensitive_data(str(rep_exc)))
            logger.warning(
                "Consolidated report generation failed for TestRun %s: %s",
                test_run.id,
                report_warning,
            )
    return report_warning


@with_model_of(BackgroundJob)
def execute_capability_plan_job_sync(
    job_id: int,
    *,
    registry: Any | None = None,
    db_factory: Any | None = None,
) -> dict[str, Any]:
    """Execute a persisted capability plan BackgroundJob through its registered TestingCapability."""
    from app.models.project import Project
    from app.models.user import User
    from app.security.access_control import verify_project_access
    from app.security.execution_policy import enforce_test_execution_policy, enforce_verified_target
    from app.security.redaction import redact_sensitive_data
    from app.security.target_validation import validate_target_url
    from app.testing_library.case_mapping import resolve_job_cases
    from app.testing_library.contracts import CapabilityExecutionInput, CapabilityExecutionResult

    session_maker = db_factory or SessionLocal
    db = session_maker()
    try:
        job = _claim_queued_job(db, job_id)
        if job is None:
            return {"job_id": job_id, "skipped": True}

        payload = dict(job.request_payload or {})
        cid = str(payload.get("capability_id") or "")
        run_id = payload.get("run_id")
        target_url = str(payload.get("target_url") or "")
        confirm_destructive = bool(payload.get("confirm_destructive", False))
        allow_local = bool(payload.get("allow_local", False))
        require_verified = bool(payload.get("require_verified_target", False))
        auth_profile_id = payload.get("auth_profile_id")

        project = db.query(Project).filter(Project.id == job.project_id).first()
        user = db.query(User).filter(User.id == job.user_id).first()
        if project is None or user is None:
            raise ValueError("Project or user not found for capability background job.")

        verify_project_access(project, user)
        validate_target_url(target_url, allowed_domains=project.allowed_domains, allow_local=allow_local)
        enforce_verified_target(
            project,
            target_url=target_url,
            require_verified_target=require_verified,
            db=db,
            expected_project_id=project.id,
        )

        job_cases = resolve_job_cases(
            db,
            payload,
            project_id=project.id,
            module_type=job.job_type.removesuffix("_execution"),
        )
        test_cases = [tc for tc, _, _ in job_cases]

        enforce_test_execution_policy(
            project, test_cases, confirm_destructive=confirm_destructive
        )

        test_run = db.query(TestRun).filter(TestRun.id == run_id).first() if run_id else None
        if test_run is not None:
            test_run.status = "running"
            test_run.started_at = test_run.started_at or utc_now()
            test_run.total_tests = len(test_cases)
            db.commit()

        reg = registry or _default_capability_registry(db)
        cap = reg.get(cid)

        results: list[CapabilityExecutionResult] = []
        case_errors: list[str] = []
        total = len(test_cases)
        was_cancelled = False

        with _JobHeartbeat(job_id), record_live_view(job_id):
            for idx, (tc, case_id, scenario) in enumerate(job_cases):
                if _is_job_cancelled(job_id):
                    was_cancelled = True
                    break
                if _was_job_given_up(job_id):
                    break
                pct = 15 + int(((idx) / max(1, total)) * 80)
                _update_job_progress(job_id, pct, f"Executing {cid} case {idx + 1}/{total}")

                fc_dict = (
                    scenario
                    if scenario is not None
                    else {
                        "test_case_id": case_id,
                        "module": cid,
                        "feature": tc.category,
                        "title": tc.title,
                        "description": tc.description,
                        "execution_scope": tc.module_type,
                        "steps": [
                            {
                                "step_number": 1,
                                "action": "execute",
                                "scope": tc.module_type,
                                "description": tc.title,
                                "target": tc.target_identifier,
                                "expected_outcome": tc.expected_result,
                            }
                        ],
                        "expected_results": [{"summary": tc.expected_result}],
                    }
                )
                try:
                    exec_res = cap.execute(
                        CapabilityExecutionInput(
                            project_id=project.id,
                            target_url=target_url,
                            scenario=fc_dict,
                            auth_profile_id=auth_profile_id,
                            confirm_destructive=confirm_destructive,
                            allow_local=allow_local,
                            options={
                                "project": project,
                                "test_case": tc,
                                "test_run": test_run,
                                "user_id": user.id,
                                "require_verified_target": require_verified,
                                "defer_run_finalization": True,
                            },
                        )
                    )
                    results.append(exec_res)
                except Exception as case_exc:
                    safe_err = str(redact_sensitive_data(str(case_exc)))
                    case_errors.append(f"TestCase #{tc.id}: {safe_err}")
                    results.append(
                        CapabilityExecutionResult(
                            capability_id=cid,
                            scenario_id=str(fc_dict.get("test_case_id") or f"CASE-{tc.id}"),
                            execution_state="EXECUTION_ERROR",
                            functional_outcome="INCONCLUSIVE",
                            bug_classification="INFRASTRUCTURE_ERROR",
                            error_message=safe_err,
                        )
                    )

        if not was_cancelled and _is_job_cancelled(job_id):
            was_cancelled = True

        given_up = _was_job_given_up(job_id)
        report_warning: str | None = None
        if test_run is not None:
            report_warning = _finalize_capability_test_run(
                db,
                test_run,
                cancelled=was_cancelled,
                case_errors=case_errors,
                given_up=given_up,
            )

        report_summary = cap.summarize_for_report(results)
        result_ref = redact_sensitive_data(
            {
                "capability_id": cid,
                "plan_id": payload.get("plan_id"),
                "run_id": run_id,
                "rag_attribution": payload.get("rag_attribution") or [],
                "report_summary": report_summary,
                "case_errors": case_errors,
                **({"report_warning": report_warning} if report_warning else {}),
            }
        )
        if was_cancelled:
            db.refresh(job)
            job.status = "cancelled"
            job.result_reference = result_ref
            job.completed_at = job.completed_at or utc_now()
            db.commit()
        elif case_errors:
            db.refresh(job)
            if job.status == "running":
                job.status = "failed"
                job.current_step = f"Capability '{cid}' failed ({len(case_errors)} case error(s))"[:255]
                job.error_details = "; ".join(case_errors)[:2000]
                job.result_reference = result_ref
                job.completed_at = utc_now()
                db.commit()
        else:
            _mark_job_completed(db, job, result_ref, f"Capability '{cid}' completed ({len(results)} case(s))")
        return {"job_id": job_id, **result_ref}
    except Exception as exc:
        safe_err = str(redact_sensitive_data(str(exc)))
        logger.exception("Capability job %s failed", job_id)
        _mark_job_failed(db, job_id, RuntimeError(safe_err))
        return {"job_id": job_id, "status": "failed", "error": safe_err}
    finally:
        db.close()


@celery_app.task(
    name="workers.run_capability_plan_job",
    max_retries=0,
)
def run_capability_plan_job_task(job_id: int) -> dict[str, Any]:
    return execute_capability_plan_job_sync(job_id)
