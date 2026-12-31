"""Source code of a project: upload it, start its analysis (a background job), and read or delete the results."""
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session, defer

from app.api.jobs import _compute_idempotency_key, _create_job_record, _find_active_duplicate, _get_project_or_404
from app.config import settings
from app.database.session import get_db
from app.models.code_analysis import CodeAnalysis
from app.models.job import BackgroundJob
from app.models.project import Project
from app.models.user import User
from app.schemas.code_analysis import (
    CodeAnalysisRequest,
    CodeAnalysisResponse,
    CodeAnalysisSummary,
    CodeOptionsResponse,
    CodeUploadResponse,
)
from app.schemas.job import BackgroundJobResponse
from app.security.access_control import get_current_user, record_audit_event, verify_project_access
from app.services.code_source import (
    MAX_UPLOAD_BYTES,
    CodeSourceError,
    allowed_folder,
    new_upload_id,
    project_folder,
    snapshot_path,
    upload_path,
)
from app.services.job_lifecycle import publish
from app.services import ai_models
from app.services.test_generator import ai_is_configured
from app.workers.jobs_worker import code_analysis_job_task

router = APIRouter(tags=["code-analysis"])


def _project(project_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Project:
    return verify_project_access(_get_project_or_404(project_id, db), current_user)


def _analysis(analysis_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> CodeAnalysis:
    analysis = db.get(CodeAnalysis, analysis_id)
    if analysis is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Code analysis not found")
    verify_project_access(db.get_one(Project, analysis.project_id), current_user)
    return analysis


@router.get("/api/v1/projects/{project_id}/code/options", response_model=CodeOptionsResponse)
def code_options(project: Project = Depends(_project)) -> CodeOptionsResponse:
    return CodeOptionsResponse(
        folders_allowed=any(f.strip() for f in settings.CODE_FOLDERS),
        ai_available=ai_is_configured(),
        ai_may_keep_code=project.ai_model.endswith(":free") if project.ai_model
        else bool(settings.OPENROUTER_API_KEY.strip()) and ":free" in settings.OPENROUTER_MODEL,
        max_upload_bytes=MAX_UPLOAD_BYTES,
    )


@router.post(
    "/api/v1/projects/{project_id}/code/upload",
    response_model=CodeUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_code(request: Request, project: Project = Depends(_project)) -> CodeUploadResponse:
    """The ZIP file is the body of the request (application/zip). It is deleted as soon as it was analysed."""
    upload_id = new_upload_id()
    path = upload_path(project.id, upload_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    for earlier in project_folder(project.id).glob("upload-*.zip"):
        _delete_if_old(earlier)
    size, complete = 0, False
    try:
        with path.open("wb") as file:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail=f"The ZIP file is larger than {MAX_UPLOAD_BYTES // 1024 // 1024} MB. Leave out node_modules, vendor and media.",
                    )
                file.write(chunk)
        with path.open("rb") as file:
            if file.read(4) != b"PK\x03\x04":
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The file is not a ZIP file.")
        complete = True
    finally:
        if not complete:
            path.unlink(missing_ok=True)
    return CodeUploadResponse(upload_id=upload_id, size_bytes=size)


def _delete_if_old(path: Path, hours: int = 24) -> None:
    """Uploads whose analysis was never started. A newer one can still be waiting for the worker."""
    try:
        if time.time() - path.stat().st_mtime > hours * 3600:
            path.unlink()
    except OSError:
        pass


@router.post(
    "/api/v1/projects/{project_id}/jobs/code-analysis",
    response_model=BackgroundJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def enqueue_code_analysis_job(
    payload: CodeAnalysisRequest,
    project: Project = Depends(_project),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BackgroundJob:
    try:
        if payload.folder:
            allowed_folder(payload.folder)
        elif not upload_path(project.id, str(payload.upload_id)).is_file():
            raise CodeSourceError("The uploaded file was not found. Upload it again.")
    except CodeSourceError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    req_data = payload.model_dump()
    idem_key = _compute_idempotency_key("code_analysis", project.id, req_data)
    existing = _find_active_duplicate(db, project.id, idem_key)
    if existing is not None:
        return existing
    job = _create_job_record(
        db, project=project, user=current_user, job_type="code_analysis", request_payload=req_data, idempotency_key=idem_key,
        audit={"ai_may_read_code": payload.use_ai},
    )
    publish(db, code_analysis_job_task, job.id, job=job)
    db.refresh(job)
    return job


@router.get("/api/v1/projects/{project_id}/code/analyses", response_model=list[CodeAnalysisSummary])
def list_code_analyses(project: Project = Depends(_project), db: Session = Depends(get_db)) -> list[CodeAnalysis]:
    """Newest first, without the findings."""
    return (
        db.query(CodeAnalysis)
        .options(defer(CodeAnalysis.results))
        .filter(CodeAnalysis.project_id == project.id)
        .order_by(CodeAnalysis.id.desc())
        .limit(50)
        .all()
    )


@router.get("/api/v1/code/analyses/{analysis_id}", response_model=CodeAnalysisResponse)
def get_code_analysis(analysis: CodeAnalysis = Depends(_analysis)) -> CodeAnalysis:
    return analysis


@router.delete("/api/v1/code/analyses/{analysis_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_code_analysis(
    analysis: CodeAnalysis = Depends(_analysis),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    """Delete the result and the stored code. Endpoints and tests that came from it stay."""
    record_audit_event(
        db,
        user_id=current_user.id,
        project_id=analysis.project_id,
        action="code_analysis.deleted",
        entity_type="code_analysis",
        entity_id=analysis.id,
    )
    path = snapshot_path(analysis.project_id, analysis.id)
    db.delete(analysis)
    db.commit()
    path.unlink(missing_ok=True)
