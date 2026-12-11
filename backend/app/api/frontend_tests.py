from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.api.jobs import enqueue_frontend_generation_job, enqueue_website_crawl_job
from app.config import settings
from app.database.session import get_db
from app.models.discovery import DiscoveredPage
from app.models.execution import TestRun
from app.models.project import Project
from app.models.user import User
from app.schemas.discovery import (
    DiscoveredPageResponse,
    FrontendDiscoverRequest,
)
from app.schemas.execution import FrontendRunCreate, TestRunResponse
from app.schemas.job import BackgroundJobResponse
from app.schemas.test_generation import (
    GenerateTestsRequest,
)
from app.security.access_control import get_current_user, verify_project_access
from app.security.execution_policy import enforce_test_execution_policy
from app.services.test_review import TestReviewService
from app.workers.frontend_worker import execute_frontend_run_sync, run_frontend_tests_task

router = APIRouter(prefix="/api/v1/projects/{project_id}/frontend", tags=["frontend-testing"])


@router.post(
    "/discover",
    response_model=BackgroundJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    deprecated=True,
)
def discover_frontend_routes(
    project_id: int,
    response: Response,
    payload: FrontendDiscoverRequest = FrontendDiscoverRequest(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BackgroundJobResponse:
    """Deprecated legacy route; delegates to persistent Celery website_crawl job."""
    response.headers["Deprecation"] = "true"
    response.headers["Link"] = (
        f'</api/v1/projects/{project_id}/jobs/discover>; rel="successor-version"'
    )
    return enqueue_website_crawl_job(
        project_id=project_id,
        payload=payload,
        current_user=current_user,
        db=db,
    )


@router.get("/pages", response_model=list[DiscoveredPageResponse])
def list_discovered_pages(
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[DiscoveredPage]:
    project = db.query(Project).filter(Project.id == project_id).first()
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    verify_project_access(project, current_user)

    return (
        db.query(DiscoveredPage)
        .filter(DiscoveredPage.project_id == project_id)
        .order_by(DiscoveredPage.id.asc())
        .all()
    )


@router.post(
    "/generate-tests",
    response_model=BackgroundJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    deprecated=True,
)
def generate_frontend_tests(
    project_id: int,
    response: Response,
    payload: GenerateTestsRequest = GenerateTestsRequest(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BackgroundJobResponse:
    """Deprecated legacy route; delegates to persistent Celery frontend_test_generation job."""
    response.headers["Deprecation"] = "true"
    response.headers["Link"] = (
        f'</api/v1/projects/{project_id}/jobs/generate-frontend>; rel="successor-version"'
    )
    return enqueue_frontend_generation_job(
        project_id=project_id,
        payload=payload,
        current_user=current_user,
        db=db,
    )


@router.post("/runs", response_model=TestRunResponse, status_code=status.HTTP_201_CREATED)
def start_frontend_run(
    project_id: int,
    payload: FrontendRunCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TestRun:
    project = db.query(Project).filter(Project.id == project_id).first()
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    verify_project_access(project, current_user)

    cases = TestReviewService(db).verify_approved_for_execution(
        project_id, "frontend", payload.test_case_ids
    )
    enforce_test_execution_policy(
        project, cases, confirm_destructive=payload.confirm_destructive
    )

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
    db.add(run)
    db.commit()
    db.refresh(run)

    if payload.async_mode:
        task = run_frontend_tests_task.delay(
            run.id,
            payload.test_case_ids,
            payload.confirm_destructive,
            settings.ALLOW_LOCAL_TARGETS,
        )
        run.celery_task_id = task.id
        db.commit()
        db.refresh(run)
    else:
        execute_frontend_run_sync(
            run.id,
            payload.test_case_ids,
            confirm_destructive=payload.confirm_destructive,
            allow_local=settings.ALLOW_LOCAL_TARGETS,
        )
        db.commit()
        db.refresh(run)

    return run


@router.get("/runs", response_model=list[TestRunResponse])
def list_frontend_runs(
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[TestRun]:
    project = db.query(Project).filter(Project.id == project_id).first()
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    verify_project_access(project, current_user)
    return (
        db.query(TestRun)
        .filter(TestRun.project_id == project_id, TestRun.module_type == "frontend")
        .order_by(TestRun.id.desc())
        .all()
    )
