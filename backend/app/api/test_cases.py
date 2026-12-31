from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.models.project import Project
from app.models.test_case import TestCase
from app.models.user import User
from app.schemas.test_generation import TestBatchResponse, TestCaseResponse
from app.schemas.test_review import (
    ApproveTestCaseRequest,
    BatchApproveRequest,
    BatchApproveResponse,
    RejectTestCaseRequest,
    TestCaseUpdate,
)
from app.security.access_control import get_current_user, verify_project_access
from app.services.test_batches import list_test_batches
from app.services.test_review import TestReviewService

router = APIRouter(tags=["test-cases"])


def _get_project_or_404(project_id: int, db: Session) -> Project:
    project = db.query(Project).filter(Project.id == project_id).first()
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return project


def _get_test_case_or_404(test_case_id: int, db: Session) -> TestCase:
    tc = db.query(TestCase).filter(TestCase.id == test_case_id).first()
    if tc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Test case not found")
    return tc


@router.get("/api/v1/projects/{project_id}/test-cases", response_model=list[TestCaseResponse])
def list_project_test_cases(
    project_id: int,
    module_type: Optional[str] = Query(default=None),
    approval_status: Optional[str] = Query(default=None),
    severity: Optional[str] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[TestCase]:
    project = _get_project_or_404(project_id, db)
    verify_project_access(project, current_user)
    return TestReviewService(db).list_test_cases(
        project_id,
        module_type=module_type,
        approval_status=approval_status,
        severity=severity,
    )


@router.get("/api/v1/projects/{project_id}/test-batches", response_model=list[TestBatchResponse])
def list_project_test_batches(
    project_id: int,
    module_type: Literal["frontend", "backend"] = Query(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """Every generation run that saved tests, newest first."""
    project = _get_project_or_404(project_id, db)
    verify_project_access(project, current_user)
    return list_test_batches(db, project_id, module_type)


@router.get("/api/v1/test-cases/{test_case_id}", response_model=TestCaseResponse)
def get_test_case(
    test_case_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TestCase:
    tc = _get_test_case_or_404(test_case_id, db)
    verify_project_access(_get_project_or_404(tc.project_id, db), current_user)
    return tc


@router.patch("/api/v1/test-cases/{test_case_id}", response_model=TestCaseResponse)
def update_test_case(
    test_case_id: int,
    payload: TestCaseUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TestCase:
    tc = _get_test_case_or_404(test_case_id, db)
    verify_project_access(_get_project_or_404(tc.project_id, db), current_user)
    return TestReviewService(db, current_user.id).update_test_case(tc, payload)


@router.post("/api/v1/test-cases/{test_case_id}/approve", response_model=TestCaseResponse)
def approve_test_case(
    test_case_id: int,
    payload: ApproveTestCaseRequest = ApproveTestCaseRequest(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TestCase:
    tc = _get_test_case_or_404(test_case_id, db)
    verify_project_access(_get_project_or_404(tc.project_id, db), current_user)
    try:
        return TestReviewService(db, current_user.id).approve_test_case(
            tc, confirm_destructive=payload.confirm_destructive
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/api/v1/test-cases/{test_case_id}/reject", response_model=TestCaseResponse)
def reject_test_case(
    test_case_id: int,
    payload: RejectTestCaseRequest = RejectTestCaseRequest(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TestCase:
    tc = _get_test_case_or_404(test_case_id, db)
    verify_project_access(_get_project_or_404(tc.project_id, db), current_user)
    return TestReviewService(db, current_user.id).reject_test_case(tc, reason=payload.reason)


@router.post(
    "/api/v1/projects/{project_id}/test-cases/batch-approve",
    response_model=BatchApproveResponse,
)
def batch_approve_test_cases(
    project_id: int,
    payload: BatchApproveRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BatchApproveResponse:
    project = _get_project_or_404(project_id, db)
    verify_project_access(project, current_user)
    try:
        approved = TestReviewService(db, current_user.id).batch_approve(
            project_id,
            payload.test_case_ids,
            confirm_destructive=payload.confirm_destructive,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return BatchApproveResponse(
        project_id=project_id,
        approved_count=len(approved),
        approved_ids=[c.id for c in approved],
    )
