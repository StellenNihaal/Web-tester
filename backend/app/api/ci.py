"""For CI workflows such as a GitHub Action: keys of a project, and what a workflow may do with one."""
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy.orm import Session

from app.api.project_home import _audit, _project
from app.database.session import get_db
from app.models.execution import TestRun
from app.models.project import Project
from app.models.project_extras import CiKey
from app.models.user import User
from app.schemas.ci import CiKeyCreate, CiKeyCreated, CiKeyResponse, CiRunResult, CiRunStarted
from app.security.access_control import get_current_user
from app.services.ci_runs import MAX_KEYS, comment_text, find_key, new_key, result_of
from app.services.test_schedules import start_approved_tests

router = APIRouter(prefix="/api/v1", tags=["ci"])


@router.get("/projects/{project_id}/ci-keys", response_model=list[CiKeyResponse])
def list_keys(project: Project = Depends(_project), db: Session = Depends(get_db)) -> list[CiKey]:
    return db.query(CiKey).filter(CiKey.project_id == project.id).order_by(CiKey.id.desc()).all()


@router.post("/projects/{project_id}/ci-keys", response_model=CiKeyCreated, status_code=status.HTTP_201_CREATED)
def create_key(
    payload: CiKeyCreate, project: Project = Depends(_project), current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> CiKeyCreated:
    if db.query(CiKey.id).filter(CiKey.project_id == project.id).count() >= MAX_KEYS:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"A project can have {MAX_KEYS} keys. Delete one you no longer use.")
    row, key = new_key(db, project, current_user, payload.name)
    _audit(db, current_user, project, "ci_key.created", "ci_key", row.name, row.id)
    db.commit()
    return CiKeyCreated(**CiKeyResponse.model_validate(row).model_dump(), key=key)


@router.delete("/projects/{project_id}/ci-keys/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_key(
    key_id: int, project: Project = Depends(_project), current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> Response:
    row = db.get(CiKey, key_id)
    if row is None or row.project_id != project.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Key not found")
    _audit(db, current_user, project, "ci_key.deleted", "ci_key", row.name, row.id)
    db.delete(row)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _with_key(authorization: str | None = Header(default=None), db: Session = Depends(get_db)) -> tuple[CiKey, Project, User]:
    scheme, _, key = (authorization or "").partition(" ")
    found = find_key(db, key.strip()) if scheme.lower() == "bearer" else None
    if found is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="The key is missing, wrong or deleted.")
    return found


@router.post("/ci/runs", response_model=CiRunStarted, status_code=status.HTTP_202_ACCEPTED)
def start_runs(
    format: Literal["json", "text"] = "json", access: tuple[CiKey, Project, User] = Depends(_with_key), db: Session = Depends(get_db)
) -> CiRunStarted | Response:
    """Starts the approved tests that leave data unchanged. While the same tests already run, answers with that run.

    As text: the ids with commas between them, so a workflow needs no program that reads JSON.
    """
    row, project, user = access
    run_ids = list(start_approved_tests(db, project.id, user))
    if not run_ids:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Nothing to run: the project has no approved test that leaves data unchanged.")
    _audit(db, user, project, "ci_key.run_started", "ci_key", row.name, row.id)
    db.commit()
    if format == "text":
        return PlainTextResponse(",".join(map(str, run_ids)), status_code=status.HTTP_202_ACCEPTED)
    return CiRunStarted(run_ids=run_ids)


@router.get("/ci/runs", response_model=CiRunResult)
def get_result(
    ids: str = Query(..., pattern=r"^\d{1,18}(,\d{1,18}){0,3}$"),
    format: Literal["json", "text", "comment"] = "json",
    page: str | None = Query(default=None, max_length=300, pattern=r"^https?://[^\s()<>\"'\[\]]+$"),
    access: tuple[CiKey, Project, User] = Depends(_with_key),
    db: Session = Depends(get_db),
) -> CiRunResult | Response:
    """As text: the status on the first line, the summary below it. As comment: what GitHub wants for a comment.

    `page` is the address of this app, for the link to the report.
    """
    wanted = {int(i) for i in ids.split(",")}
    runs = db.query(TestRun).filter(TestRun.id.in_(wanted), TestRun.project_id == access[1].id).all()
    if len(runs) != len(wanted):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
    result = result_of(db, runs)
    if format == "comment":
        return JSONResponse({"body": comment_text(result, access[1], sorted(wanted), page)})
    return PlainTextResponse(f"{result.status}\n{result.summary}") if format == "text" else result
