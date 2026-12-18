import hashlib
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.database.session import get_db
from app.models.execution import TestResult, TestRun
from app.models.job import BackgroundJob
from app.models.project import Project
from app.models.test_case import TestCase
from app.models.user import User
from app.schemas.api_discovery import BrowserNetworkDiscoveryRequest
from app.schemas.discovery import DiscoveredPageResponse, FrontendDiscoverRequest
from app.schemas.execution import BackendRunCreate, FrontendRunCreate, TestRunResponse
from app.schemas.job import BackgroundJobResponse, BackgroundJobResultResponse
from app.schemas.seo import SeoCheckRequest
from app.schemas.test_generation import GenerateTestsRequest, TestCaseResponse
from app.security.access_control import get_current_user, record_audit_event, verify_project_access
from app.security.execution_policy import enforce_test_execution_policy
from app.services.crawl_batches import batch_belongs_to_project, pages_of_batch
from app.services.failure_explanation import result_responses
from app.services.job_lifecycle import cancel_execution, publish
from app.services.test_review import TestReviewService
from app.workers.jobs_worker import (
    api_capture_job_task,
    crawl_website_job_task,
    generate_backend_tests_job_task,
    generate_frontend_tests_job_task,
    reconcile_stale_jobs,
    run_backend_tests_job_task,
    run_frontend_tests_job_task,
    seo_check_job_task,
)

router = APIRouter(tags=["background-jobs"])


def _get_project_or_404(project_id: int, db: Session) -> Project:
    project = db.query(Project).filter(Project.id == project_id).first()
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return project


def _get_job_and_project_or_404(
    job_id: int, current_user: User, db: Session
) -> tuple[BackgroundJob, Project]:
    job = db.query(BackgroundJob).filter(BackgroundJob.id == job_id).first()
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Background job not found")
    project = _get_project_or_404(job.project_id, db)
    verify_project_access(project, current_user)
    return job, project


def _compute_idempotency_key(job_type: str, project_id: int, payload_dict: dict[str, Any]) -> str:
    raw = json.dumps({"t": job_type, "p": project_id, "d": payload_dict}, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:64]


def _find_active_duplicate(
    db: Session, project_id: int, idempotency_key: str
) -> BackgroundJob | None:
    """The unfinished job for the same request, if any.

    Holds a lock on the project until the next commit, so that identical requests arriving at the same time
    cannot both find nothing and queue the work twice.
    """
    reconcile_stale_jobs(db, project_id=project_id)
    db.commit()  # a new snapshot, which includes jobs committed while waiting for the lock
    db.query(Project.id).filter(Project.id == project_id).with_for_update().one()
    return (
        db.query(BackgroundJob)
        .filter(
            BackgroundJob.project_id == project_id,
            BackgroundJob.idempotency_key == idempotency_key,
            BackgroundJob.status.in_(["queued", "running"]),
        )
        .order_by(BackgroundJob.id.desc())
        .first()
    )


def _create_job_record(
    db: Session,
    *,
    project: Project,
    user: User,
    job_type: str,
    request_payload: dict[str, Any],
    idempotency_key: str,
    run: TestRun | None = None,
) -> BackgroundJob:
    """Store the job, with its run, before it is published: a worker can start it at once."""
    if run is not None:
        db.add(run)
        db.flush()
    job = BackgroundJob(
        project_id=project.id,
        user_id=user.id,
        job_type=job_type,
        status="queued",
        progress_percent=0,
        current_step="Queued",
        idempotency_key=idempotency_key,
        request_payload=request_payload,
        result_reference={"run_id": run.id} if run is not None else None,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


@router.post(
    "/api/v1/projects/{project_id}/jobs/discover",
    response_model=BackgroundJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def enqueue_website_crawl_job(
    project_id: int,
    payload: FrontendDiscoverRequest = FrontendDiscoverRequest(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BackgroundJob:
    project = _get_project_or_404(project_id, db)
    verify_project_access(project, current_user)
    req_data = payload.model_dump()
    idem_key = _compute_idempotency_key("website_crawl", project.id, req_data)
    existing = _find_active_duplicate(db, project.id, idem_key)
    if existing is not None:
        return existing

    job = _create_job_record(
        db,
        project=project,
        user=current_user,
        job_type="website_crawl",
        request_payload=req_data,
        idempotency_key=idem_key,
    )
    publish(db, crawl_website_job_task, job.id, job=job)
    record_audit_event(
        db,
        user_id=current_user.id,
        project_id=project.id,
        action="job.enqueued",
        entity_type="background_job",
        entity_id=job.id,
        metadata={"job_type": "website_crawl"},
    )
    db.commit()
    db.refresh(job)
    return job


@router.post(
    "/api/v1/projects/{project_id}/jobs/capture-apis",
    response_model=BackgroundJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def enqueue_api_capture_job(
    project_id: int,
    payload: BrowserNetworkDiscoveryRequest = BrowserNetworkDiscoveryRequest(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BackgroundJob:
    project = _get_project_or_404(project_id, db)
    verify_project_access(project, current_user)
    req_data = payload.model_dump()
    idem_key = _compute_idempotency_key("api_capture", project.id, req_data)
    existing = _find_active_duplicate(db, project.id, idem_key)
    if existing is not None:
        return existing

    job = _create_job_record(
        db,
        project=project,
        user=current_user,
        job_type="api_capture",
        request_payload=req_data,
        idempotency_key=idem_key,
    )
    publish(db, api_capture_job_task, job.id, job=job)
    db.refresh(job)
    return job


@router.post(
    "/api/v1/projects/{project_id}/jobs/seo-check",
    response_model=BackgroundJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def enqueue_seo_check_job(
    project_id: int,
    payload: SeoCheckRequest = SeoCheckRequest(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BackgroundJob:
    project = _get_project_or_404(project_id, db)
    verify_project_access(project, current_user)
    if payload.crawl_batch_id is not None and not batch_belongs_to_project(db, project.id, payload.crawl_batch_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Crawl batch not found in this project")
    req_data = payload.model_dump()
    idem_key = _compute_idempotency_key("seo_check", project.id, req_data)
    existing = _find_active_duplicate(db, project.id, idem_key)
    if existing is not None:
        return existing

    job = _create_job_record(
        db,
        project=project,
        user=current_user,
        job_type="seo_check",
        request_payload=req_data,
        idempotency_key=idem_key,
    )
    publish(db, seo_check_job_task, job.id, job=job)
    record_audit_event(
        db,
        user_id=current_user.id,
        project_id=project.id,
        action="job.enqueued",
        entity_type="background_job",
        entity_id=job.id,
        metadata={"job_type": "seo_check"},
    )
    db.commit()
    db.refresh(job)
    return job


@router.post(
    "/api/v1/projects/{project_id}/jobs/generate-frontend",
    response_model=BackgroundJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def enqueue_frontend_generation_job(
    project_id: int,
    payload: GenerateTestsRequest = GenerateTestsRequest(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BackgroundJob:
    project = _get_project_or_404(project_id, db)
    verify_project_access(project, current_user)
    if payload.crawl_batch_id is not None and not batch_belongs_to_project(db, project.id, payload.crawl_batch_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Crawl batch not found in this project")
    req_data = payload.model_dump()
    idem_key = _compute_idempotency_key("frontend_test_generation", project.id, req_data)
    existing = _find_active_duplicate(db, project.id, idem_key)
    if existing is not None:
        return existing

    job = _create_job_record(
        db,
        project=project,
        user=current_user,
        job_type="frontend_test_generation",
        request_payload=req_data,
        idempotency_key=idem_key,
    )
    publish(db, generate_frontend_tests_job_task, job.id, job=job)
    db.refresh(job)
    return job


@router.post(
    "/api/v1/projects/{project_id}/jobs/generate-backend",
    response_model=BackgroundJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def enqueue_backend_generation_job(
    project_id: int,
    payload: GenerateTestsRequest = GenerateTestsRequest(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BackgroundJob:
    project = _get_project_or_404(project_id, db)
    verify_project_access(project, current_user)
    req_data = payload.model_dump()
    idem_key = _compute_idempotency_key("backend_test_generation", project.id, req_data)
    existing = _find_active_duplicate(db, project.id, idem_key)
    if existing is not None:
        return existing

    job = _create_job_record(
        db,
        project=project,
        user=current_user,
        job_type="backend_test_generation",
        request_payload=req_data,
        idempotency_key=idem_key,
    )
    publish(db, generate_backend_tests_job_task, job.id, job=job)
    db.refresh(job)
    return job


@router.post(
    "/api/v1/projects/{project_id}/jobs/run-frontend",
    response_model=BackgroundJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def enqueue_frontend_execution_job(
    project_id: int,
    payload: FrontendRunCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BackgroundJob:
    project = _get_project_or_404(project_id, db)
    verify_project_access(project, current_user)
    cases = TestReviewService(db).verify_approved_for_execution(
        project_id, "frontend", payload.test_case_ids
    )
    enforce_test_execution_policy(project, cases, confirm_destructive=payload.confirm_destructive)

    req_data = payload.model_dump()
    idem_key = _compute_idempotency_key("frontend_execution", project.id, req_data)
    existing = _find_active_duplicate(db, project.id, idem_key)
    if existing is not None:
        return existing

    run = TestRun(
        project_id=project.id,
        module_type="frontend",
        auth_profile_id=payload.auth_profile_id,
        browser=payload.browser,
        viewport_width=payload.viewport_width,
        viewport_height=payload.viewport_height,
        status="queued",
        total_tests=len(cases),
        created_by=current_user.id,
    )
    job = _create_job_record(
        db,
        project=project,
        user=current_user,
        job_type="frontend_execution",
        request_payload=req_data,
        idempotency_key=idem_key,
        run=run,
    )
    publish(
        db,
        run_frontend_tests_job_task,
        job.id,
        run.id,
        payload.test_case_ids,
        payload.confirm_destructive,
        settings.ALLOW_LOCAL_TARGETS,
        job=job,
        run=run,
    )
    db.refresh(job)
    return job


@router.post(
    "/api/v1/projects/{project_id}/jobs/run-backend",
    response_model=BackgroundJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def enqueue_backend_execution_job(
    project_id: int,
    payload: BackendRunCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BackgroundJob:
    project = _get_project_or_404(project_id, db)
    verify_project_access(project, current_user)
    cases = TestReviewService(db).verify_approved_for_execution(
        project_id, "backend", payload.test_case_ids
    )
    enforce_test_execution_policy(project, cases, confirm_destructive=payload.confirm_destructive)

    req_data = payload.model_dump()
    idem_key = _compute_idempotency_key("backend_execution", project.id, req_data)
    existing = _find_active_duplicate(db, project.id, idem_key)
    if existing is not None:
        return existing

    run = TestRun(
        project_id=project.id,
        module_type="backend",
        auth_profile_id=payload.auth_profile_id,
        status="queued",
        total_tests=len(cases),
        created_by=current_user.id,
    )
    job = _create_job_record(
        db,
        project=project,
        user=current_user,
        job_type="backend_execution",
        request_payload=req_data,
        idempotency_key=idem_key,
        run=run,
    )
    publish(
        db,
        run_backend_tests_job_task,
        job.id,
        run.id,
        payload.test_case_ids,
        payload.confirm_destructive,
        settings.ALLOW_LOCAL_TARGETS,
        job=job,
        run=run,
    )
    db.refresh(job)
    return job


@router.get("/api/v1/jobs/active", response_model=list[BackgroundJobResponse])
def list_active_jobs_for_user(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[BackgroundJob]:
    reconcile_stale_jobs(db)
    query = db.query(BackgroundJob).filter(BackgroundJob.status.in_(["queued", "running"]))
    if current_user.role != "admin":
        query = query.filter(BackgroundJob.user_id == current_user.id)
    return query.order_by(BackgroundJob.id.desc()).all()


@router.get("/api/v1/jobs/{job_id}", response_model=BackgroundJobResponse)
def get_job_status(
    job_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BackgroundJob:
    reconcile_stale_jobs(db)
    job, _ = _get_job_and_project_or_404(job_id, current_user, db)
    return job


@router.get("/api/v1/projects/{project_id}/jobs", response_model=list[BackgroundJobResponse])
def list_project_jobs(
    project_id: int,
    limit: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[BackgroundJob]:
    project = _get_project_or_404(project_id, db)
    verify_project_access(project, current_user)
    reconcile_stale_jobs(db, project_id=project.id)
    return (
        db.query(BackgroundJob)
        .filter(BackgroundJob.project_id == project.id)
        .order_by(BackgroundJob.id.desc())
        .limit(limit)
        .all()
    )


@router.get("/api/v1/jobs/{job_id}/result", response_model=BackgroundJobResultResponse)
def get_job_result(
    job_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BackgroundJobResultResponse:
    job, _ = _get_job_and_project_or_404(job_id, current_user, db)
    if job.status != "completed":
        return BackgroundJobResultResponse(
            job=BackgroundJobResponse.model_validate(job),
            data=None,
        )

    ref = job.result_reference or {}
    data: Any = ref
    if job.job_type == "website_crawl":
        pages = pages_of_batch(db, job.project_id, ref.get("crawl_batch_id"))
        data = {
            "project_id": job.project_id,
            "pages_discovered": len(pages),
            "pages": [DiscoveredPageResponse.model_validate(p).model_dump(mode="json") for p in pages],
        }
    elif job.job_type in ("frontend_test_generation", "backend_test_generation"):
        ids = ref.get("test_case_ids") or []
        cases = (
            db.query(TestCase)
            .filter(TestCase.id.in_(ids))
            .order_by(TestCase.id.asc())
            .all()
            if ids
            else []
        )
        data = {
            "project_id": job.project_id,
            "module_type": ref.get("module_type"),
            "generated_count": len(cases),
            "test_cases": [TestCaseResponse.model_validate(c).model_dump(mode="json") for c in cases],
        }
    elif job.job_type in ("frontend_execution", "backend_execution"):
        run_id = ref.get("run_id")
        run = db.query(TestRun).filter(TestRun.id == run_id).first() if run_id else None
        results = (
            db.query(TestResult)
            .options(joinedload(TestResult.artifacts))
            .filter(TestResult.test_run_id == run_id)
            .order_by(TestResult.id.asc())
            .all()
            if run_id
            else []
        )
        data = {
            "run": TestRunResponse.model_validate(run).model_dump(mode="json") if run else None,
            "results": [r.model_dump(mode="json") for r in result_responses(db, results)],
        }

    return BackgroundJobResultResponse(
        job=BackgroundJobResponse.model_validate(job),
        data=data,
    )


@router.post("/api/v1/jobs/{job_id}/cancel", response_model=BackgroundJobResponse)
def cancel_job(
    job_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BackgroundJob:
    job, project = _get_job_and_project_or_404(job_id, current_user, db)
    if job.status in ("completed", "failed", "cancelled"):
        return job

    # No Celery revoke: the workers do not listen to remote control. They check this status before and during a job.
    cancel_execution(db, job=job)
    record_audit_event(
        db,
        user_id=current_user.id,
        project_id=project.id,
        action="job.cancelled",
        entity_type="background_job",
        entity_id=job.id,
    )
    db.commit()
    db.refresh(job)
    return job
