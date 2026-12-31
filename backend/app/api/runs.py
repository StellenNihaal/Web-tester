from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.database.session import get_db
from app.models.execution import TestResult, TestRun
from app.models.project import Project
from app.models.user import User
from app.schemas.execution import (
    CombinedRunCreate,
    CombinedRunResponse,
    TestResultResponse,
    TestRunResponse,
)
from app.security.access_control import get_current_user, verify_project_access
from app.security.execution_policy import enforce_test_execution_policy
from app.services.devices import with_size
from app.services.failure_explanation import result_responses
from app.services.job_lifecycle import cancel_execution, publish
from app.services.test_batches import add_batch_numbers
from app.services.test_review import TestReviewService
from app.workers.backend_worker import execute_backend_run_sync, run_backend_tests_task
from app.workers.frontend_worker import execute_frontend_run_sync, run_frontend_tests_task

router = APIRouter(tags=["execution"])


def _get_default_user_id(db: Session) -> int:
    user = db.query(User).order_by(User.id.asc()).first()
    if user is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No workspace user exists.")
    return user.id


@router.get("/api/v1/runs/{run_id}", response_model=TestRunResponse)
def get_test_run(
    run_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TestRun:
    run = db.query(TestRun).filter(TestRun.id == run_id).first()
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Test run not found")
    project = db.query(Project).filter(Project.id == run.project_id).first()
    if project:
        verify_project_access(project, current_user)
    return add_batch_numbers(db, run.project_id, run.module_type, [run])[0]


@router.get("/api/v1/runs/{run_id}/results", response_model=list[TestResultResponse])
def get_test_run_results(
    run_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[TestResultResponse]:
    run = db.query(TestRun).filter(TestRun.id == run_id).first()
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Test run not found")
    project = db.query(Project).filter(Project.id == run.project_id).first()
    if project:
        verify_project_access(project, current_user)
    results = (
        db.query(TestResult)
        .options(joinedload(TestResult.artifacts))
        .filter(TestResult.test_run_id == run_id)
        .order_by(TestResult.id.asc())
        .all()
    )
    return result_responses(db, results)


@router.post("/api/v1/runs/{run_id}/cancel", response_model=TestRunResponse)
def cancel_test_run(
    run_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TestRun:
    run = db.query(TestRun).filter(TestRun.id == run_id).first()
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Test run not found")
    project = db.query(Project).filter(Project.id == run.project_id).first()
    if project:
        verify_project_access(project, current_user)
    if run.status in ("queued", "running"):
        cancel_execution(db, run=run)
        db.commit()
        db.refresh(run)
    return run


@router.post("/api/v1/projects/{project_id}/runs/combined", response_model=CombinedRunResponse)
def run_combined_tests(
    project_id: int,
    payload: CombinedRunCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CombinedRunResponse:
    """Execute independent frontend and backend approved test suites together."""
    project = db.query(Project).filter(Project.id == project_id).first()
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    verify_project_access(project, current_user)
    if not payload.frontend_test_case_ids and not payload.backend_test_case_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide at least one frontend or backend test case ID.",
        )

    review = TestReviewService(db)
    user_id = current_user.id
    fe_run: TestRun | None = None
    be_run: TestRun | None = None

    if payload.frontend_test_case_ids:
        fe_cases = review.verify_approved_for_execution(
            project_id, "frontend", payload.frontend_test_case_ids
        )
        enforce_test_execution_policy(
            project, fe_cases, confirm_destructive=payload.confirm_destructive
        )
        payload = with_size(payload, project)
        fe_run = TestRun(
            project_id=project_id,
            module_type="frontend",
            auth_profile_id=payload.frontend_auth_profile_id,
            browser=payload.browser,
            viewport_width=payload.viewport_width,
            viewport_height=payload.viewport_height,
            status="queued",
            total_tests=len(fe_cases),
            created_by=user_id,
        )
        db.add(fe_run)
        db.commit()
        db.refresh(fe_run)

        if payload.async_mode:
            publish(
                db,
                run_frontend_tests_task,
                fe_run.id,
                payload.frontend_test_case_ids,
                payload.confirm_destructive,
                settings.ALLOW_LOCAL_TARGETS,
                run=fe_run,
            )
            db.refresh(fe_run)
        else:
            execute_frontend_run_sync(
                fe_run.id,
                payload.frontend_test_case_ids,
                confirm_destructive=payload.confirm_destructive,
                allow_local=settings.ALLOW_LOCAL_TARGETS,
            )
            db.commit()
            db.refresh(fe_run)

    if payload.backend_test_case_ids:
        be_cases = review.verify_approved_for_execution(
            project_id, "backend", payload.backend_test_case_ids
        )
        enforce_test_execution_policy(
            project, be_cases, confirm_destructive=payload.confirm_destructive
        )
        be_run = TestRun(
            project_id=project_id,
            module_type="backend",
            auth_profile_id=payload.backend_auth_profile_id,
            status="queued",
            total_tests=len(be_cases),
            created_by=user_id,
        )
        db.add(be_run)
        db.commit()
        db.refresh(be_run)

        if payload.async_mode:
            publish(
                db,
                run_backend_tests_task,
                be_run.id,
                payload.backend_test_case_ids,
                payload.confirm_destructive,
                settings.ALLOW_LOCAL_TARGETS,
                run=be_run,
            )
            db.refresh(be_run)
        else:
            execute_backend_run_sync(
                be_run.id,
                payload.backend_test_case_ids,
                confirm_destructive=payload.confirm_destructive,
                allow_local=settings.ALLOW_LOCAL_TARGETS,
            )
            db.commit()
            db.refresh(be_run)

    return CombinedRunResponse(
        frontend_run=TestRunResponse.model_validate(fe_run) if fe_run else None,
        backend_run=TestRunResponse.model_validate(be_run) if be_run else None,
    )
