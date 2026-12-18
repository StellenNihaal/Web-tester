from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.api.jobs import enqueue_backend_generation_job
from app.config import settings
from app.database.session import get_db
from app.models.discovery import DiscoveredEndpoint
from app.models.execution import TestRun
from app.models.project import Project
from app.models.user import User
from app.schemas.api_discovery import (
    ApiDiscoveryResponse,
    BrowserNetworkDiscoveryRequest,
    DiscoveredEndpointResponse,
    ManualEndpointsRequest,
    OpenAPIDiscoveryRequest,
    PostmanDiscoveryRequest,
)
from app.schemas.execution import BackendRunCreate, TestRunResponse
from app.schemas.job import BackgroundJobResponse
from app.schemas.test_generation import (
    GenerateTestsRequest,
)
from app.security.access_control import get_current_user, verify_project_access
from app.security.execution_policy import enforce_test_execution_policy
from app.services.api_discovery import ApiDiscoveryService
from app.services.test_generator import GeminiAPIError
from app.services.job_lifecycle import publish
from app.services.test_batches import add_batch_numbers
from app.services.test_review import TestReviewService
from app.workers.backend_worker import execute_backend_run_sync, run_backend_tests_task

router = APIRouter(prefix="/api/v1/projects/{project_id}/backend", tags=["backend-testing"])


def _get_project_or_404(project_id: int, db: Session, current_user: User | None = None) -> Project:
    project = db.query(Project).filter(Project.id == project_id).first()
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    if current_user is not None:
        verify_project_access(project, current_user)
    return project


@router.post("/discover/openapi", response_model=ApiDiscoveryResponse)
def discover_from_openapi(
    project_id: int,
    payload: OpenAPIDiscoveryRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ApiDiscoveryResponse:
    project = _get_project_or_404(project_id, db, current_user)
    service = ApiDiscoveryService(db)
    try:
        endpoints = service.import_openapi(
            project,
            swagger_url=payload.swagger_url,
            spec_content=payload.spec_content,
            allow_local=settings.ALLOW_LOCAL_TARGETS,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except GeminiAPIError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    return ApiDiscoveryResponse(
        project_id=project.id,
        source="openapi",
        endpoints_discovered=len(endpoints),
        endpoints=[DiscoveredEndpointResponse.model_validate(e) for e in endpoints],
    )


@router.post("/discover/postman", response_model=ApiDiscoveryResponse)
def discover_from_postman(
    project_id: int,
    payload: PostmanDiscoveryRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ApiDiscoveryResponse:
    project = _get_project_or_404(project_id, db, current_user)
    service = ApiDiscoveryService(db)
    try:
        endpoints = service.import_postman(project, payload.collection_json)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except GeminiAPIError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    return ApiDiscoveryResponse(
        project_id=project.id,
        source="postman",
        endpoints_discovered=len(endpoints),
        endpoints=[DiscoveredEndpointResponse.model_validate(e) for e in endpoints],
    )


@router.post("/discover/browser-network", response_model=ApiDiscoveryResponse, deprecated=True)
def discover_from_browser_network(
    project_id: int,
    payload: BrowserNetworkDiscoveryRequest = BrowserNetworkDiscoveryRequest(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ApiDiscoveryResponse:
    """Waits for the whole capture. `jobs/capture-apis` does the same in the background."""
    project = _get_project_or_404(project_id, db, current_user)
    service = ApiDiscoveryService(db)
    try:
        endpoints = service.capture_browser_network(
            project, **payload.model_dump(), allow_local=settings.ALLOW_LOCAL_TARGETS
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return ApiDiscoveryResponse(
        project_id=project.id,
        source="browser_network",
        endpoints_discovered=len(endpoints),
        endpoints=[DiscoveredEndpointResponse.model_validate(e) for e in endpoints],
    )


@router.post("/discover/endpoints", response_model=ApiDiscoveryResponse)
def add_manual_endpoints(
    project_id: int,
    payload: ManualEndpointsRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ApiDiscoveryResponse:
    project = _get_project_or_404(project_id, db, current_user)
    service = ApiDiscoveryService(db)
    endpoints = service.add_manual_endpoints(project, payload.endpoints)
    return ApiDiscoveryResponse(
        project_id=project.id,
        source="manual",
        endpoints_discovered=len(endpoints),
        endpoints=[DiscoveredEndpointResponse.model_validate(e) for e in endpoints],
    )


@router.get("/endpoints", response_model=list[DiscoveredEndpointResponse])
def list_discovered_endpoints(
    project_id: int,
    method: Optional[str] = Query(default=None),
    source: Optional[str] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[DiscoveredEndpoint]:
    _get_project_or_404(project_id, db, current_user)
    query = db.query(DiscoveredEndpoint).filter(DiscoveredEndpoint.project_id == project_id)
    if method:
        query = query.filter(DiscoveredEndpoint.method == method.upper())
    if source:
        query = query.filter(DiscoveredEndpoint.source == source.lower())
    return query.order_by(DiscoveredEndpoint.id.asc()).all()


@router.post(
    "/generate-tests",
    response_model=BackgroundJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    deprecated=True,
)
def generate_backend_tests(
    project_id: int,
    response: Response,
    payload: GenerateTestsRequest = GenerateTestsRequest(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BackgroundJobResponse:
    """Deprecated legacy route; delegates to persistent Celery backend_test_generation job."""
    response.headers["Deprecation"] = "true"
    response.headers["Link"] = (
        f'</api/v1/projects/{project_id}/jobs/generate-backend>; rel="successor-version"'
    )
    return enqueue_backend_generation_job(
        project_id=project_id,
        payload=payload,
        current_user=current_user,
        db=db,
    )


@router.post("/runs", response_model=TestRunResponse, status_code=status.HTTP_201_CREATED)
def start_backend_run(
    project_id: int,
    payload: BackendRunCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TestRun:
    project = _get_project_or_404(project_id, db, current_user)
    cases = TestReviewService(db).verify_approved_for_execution(
        project_id, "backend", payload.test_case_ids
    )
    enforce_test_execution_policy(
        project, cases, confirm_destructive=payload.confirm_destructive
    )

    run = TestRun(
        project_id=project.id,
        module_type="backend",
        auth_profile_id=payload.auth_profile_id,
        status="queued",
        total_tests=len(cases),
        created_by=current_user.id,
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    if payload.async_mode:
        publish(
            db,
            run_backend_tests_task,
            run.id,
            payload.test_case_ids,
            payload.confirm_destructive,
            settings.ALLOW_LOCAL_TARGETS,
            run=run,
        )
        db.refresh(run)
    else:
        execute_backend_run_sync(
            run.id,
            payload.test_case_ids,
            confirm_destructive=payload.confirm_destructive,
            allow_local=settings.ALLOW_LOCAL_TARGETS,
        )
        db.commit()
        db.refresh(run)

    return run


@router.get("/runs", response_model=list[TestRunResponse])
def list_backend_runs(
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[TestRun]:
    _get_project_or_404(project_id, db, current_user)
    runs = (
        db.query(TestRun)
        .filter(TestRun.project_id == project_id, TestRun.module_type == "backend")
        .order_by(TestRun.id.desc())
        .all()
    )
    return add_batch_numbers(db, project_id, "backend", runs)
