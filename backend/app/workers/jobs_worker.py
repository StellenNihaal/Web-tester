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
    """Mark jobs stuck in 'running' beyond stale_after_s (or undispatched 'queued' auto_signup jobs) as failed."""
    from sqlalchemy import and_, or_
    from sqlalchemy.orm.attributes import flag_modified
    from app.models.execution import TestResult

    timeout_s = max(1, int(stale_after_s if stale_after_s is not None else settings.STALE_JOB_TIMEOUT_S))
    cutoff = utc_now() - timedelta(seconds=timeout_s)
    query = db.query(BackgroundJob).filter(
        or_(
            and_(BackgroundJob.status == "running", BackgroundJob.updated_at < cutoff),
            and_(
                BackgroundJob.job_type == "auto_signup",
                BackgroundJob.status == "queued",
                BackgroundJob.celery_task_id.is_(None),
                BackgroundJob.updated_at < cutoff,
            ),
        )
    )
    if project_id is not None:
        query = query.filter(BackgroundJob.project_id == project_id)

    stale_jobs = query.all()
    if not stale_jobs:
        return 0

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
            f"Auto Signup job remained in 'queued' without Celery task_id for >{timeout_s}s."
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
        run_id = ref.get("run_id") if isinstance(ref, dict) else None
        if run_id:
            run = db.query(TestRun).filter(TestRun.id == run_id).first()
            if run is not None and run.status in ("queued", "running"):
                persisted_rows = db.query(TestResult).filter(TestResult.test_run_id == run.id).all()
                if persisted_rows:
                    run.passed_tests = sum(1 for r in persisted_rows if r.status == "passed")
                    run.failed_tests = sum(1 for r in persisted_rows if r.status == "failed")
                    run.error_tests = sum(1 for r in persisted_rows if r.status == "error")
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
    elif case_errors:
        test_run.status = "failed"
    else:
        test_run.status = "completed"
    db.commit()
    db.commit()
    db.refresh(test_run)

    report_warning: str | None = None
    if not cancelled and total > 0:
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

        with _JobHeartbeat(job_id):
            for idx, (tc, case_id, scenario) in enumerate(job_cases):
                if _is_job_cancelled(job_id):
                    was_cancelled = True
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

        report_warning: str | None = None
        if test_run is not None:
            report_warning = _finalize_capability_test_run(
                db,
                test_run,
                cancelled=was_cancelled,
                case_errors=case_errors,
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
            if job.status != "cancelled":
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
