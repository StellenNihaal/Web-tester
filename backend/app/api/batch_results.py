from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database.session import get_db
from app.models.project import Project
from app.models.user import User
from app.schemas.execution import BatchResultsResponse, BatchSummaryResponse
from app.security.access_control import get_current_user, verify_project_access
from app.services.batch_results import batch_overview, batch_results

router = APIRouter(tags=["batch-results"])


def _project(project_id: int, db: Session, user: User) -> Project:
    project = db.query(Project).filter(Project.id == project_id).first()
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    verify_project_access(project, user)
    return project


@router.get("/api/v1/projects/{project_id}/{module_type}/batch-results", response_model=list[BatchSummaryResponse])
def list_batch_results(
    project_id: int,
    module_type: Literal["frontend", "backend"],
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    """One entry per test batch that was run, counted by the newest result of each test."""
    _project(project_id, db, current_user)
    return batch_overview(db, project_id, module_type)


@router.get(
    "/api/v1/projects/{project_id}/{module_type}/batch-results/{number}", response_model=BatchResultsResponse
)
def get_batch_results(
    project_id: int,
    module_type: Literal["frontend", "backend"],
    number: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """The newest result of each test of batch `number` (0: tests that belong to no batch)."""
    _project(project_id, db, current_user)
    try:
        return batch_results(db, project_id, module_type, number)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
