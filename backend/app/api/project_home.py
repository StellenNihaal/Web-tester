"""What the project page needs: an overview, documents, test files, code from GitHub, the activity log and sharing."""
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session, joinedload

from app.api.uploads import receive, receive_document
from app.database.session import get_db
from app.models.execution import TestResult, TestRun
from app.models.project import Project
from app.models.project_extras import ProjectDocument, ProjectMember
from app.models.reporting import AuditLog
from app.models.user import User
from app.schemas.execution import TestResultResponse
from app.schemas.project_home import (
    ActivityItem,
    DocumentResponse,
    DocumentText,
    ExplorationNotes,
    FileNote,
    FileResponseItem,
    GitHubImport,
    GitHubImported,
    LatestResult,
    MemberAdd,
    MemberResponse,
    ProjectOverview,
)
from app.security.access_control import get_current_user, record_audit_event, verify_project_access, verify_project_owner
from app.services.activity import activity_items
from app.services.exploration_notes import exploration_notes
from app.services.failure_explanation import result_responses
from app.services.code_source import CodeSourceError, new_upload_id, upload_path
from app.services.github_source import download
from app.services.project_context import add_requirement
from app.services.project_overview import document_response, latest_results, overview
from app.services.requirement_documents import DocumentError, hide_passwords
from app.services.test_files import MAX_FILE_BYTES, TestFileError, find_test_file, save_test_file

router = APIRouter(prefix="/api/v1/projects/{project_id}", tags=["project-home"])


def _project(project_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return verify_project_access(project, current_user)


def _bad_request(exc: Exception) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


def _audit(db: Session, user: User, project: Project, action: str, entity_type: str, name: str, entity_id: int | None = None) -> None:
    record_audit_event(
        db, user_id=user.id, project_id=project.id, action=action, entity_type=entity_type, entity_id=entity_id, metadata={"name": name}
    )


@router.get("/overview", response_model=ProjectOverview)
def get_overview(
    project: Project = Depends(_project), current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> ProjectOverview:
    return overview(db, project, current_user)


@router.get("/latest-results", response_model=list[LatestResult])
def get_latest_results(project: Project = Depends(_project), db: Session = Depends(get_db)) -> list[LatestResult]:
    """Tests that never ran are not in the list."""
    return latest_results(db, project.id)


@router.get("/exploration-notes", response_model=ExplorationNotes | None)
def get_exploration_notes(project: Project = Depends(_project), db: Session = Depends(get_db)) -> ExplorationNotes | None:
    """What the newest exploration found; null before the first one."""
    return exploration_notes(db, project)


@router.get("/test-cases/{test_case_id}/results", response_model=list[TestResultResponse])
def get_results_of_a_test(
    test_case_id: int,
    limit: int = Query(default=10, ge=1, le=30),
    project: Project = Depends(_project),
    db: Session = Depends(get_db),
) -> list[TestResultResponse]:
    """How one test ended in its last runs, newest first."""
    results = (
        db.query(TestResult)
        .join(TestRun, TestRun.id == TestResult.test_run_id)
        .options(joinedload(TestResult.artifacts))
        .filter(TestRun.project_id == project.id, TestResult.test_case_id == test_case_id)
        .order_by(TestResult.id.desc())
        .limit(limit)
        .all()
    )
    return result_responses(db, results)


@router.get("/activity", response_model=list[ActivityItem])
def get_activity(
    before_id: int | None = Query(default=None, ge=1),
    limit: int = Query(default=50, ge=1, le=100),
    project: Project = Depends(_project),
    db: Session = Depends(get_db),
) -> list[ActivityItem]:
    """Newest first. The same thing done many times at once, such as approving 20 tests, is one entry."""
    return activity_items(db, project.id, before_id=before_id, limit=limit)


# --- Documents -----------------------------------------------------------------------------------


@router.post("/documents", response_model=DocumentResponse, status_code=status.HTTP_201_CREATED)
async def add_document(
    request: Request,
    name: str = Query(..., min_length=1, max_length=200),
    project: Project = Depends(_project),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentResponse:
    """The body is the file itself. Only its text is kept, with passwords and keys masked."""
    try:
        saved = add_requirement(db, project.id, await receive_document(request, name))
    except DocumentError as exc:
        raise _bad_request(exc) from exc
    db.flush()
    _audit(db, current_user, project, "document.added", "project_document", saved.name, saved.id)
    db.commit()
    return document_response(saved)


def _document(document_id: int, project: Project = Depends(_project), db: Session = Depends(get_db)) -> ProjectDocument:
    document = db.get(ProjectDocument, document_id)
    if document is None or document.project_id != project.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    return document


@router.get("/documents/{document_id}", response_model=DocumentText)
def read_one_document(document: ProjectDocument = Depends(_document)) -> DocumentText:
    return DocumentText(**document_response(document).model_dump(), text=document.text)


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(
    document: ProjectDocument = Depends(_document),
    project: Project = Depends(_project),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    _audit(db, current_user, project, "document.deleted", "project_document", document.name, document.id)
    db.delete(document)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Files for upload steps ----------------------------------------------------------------------


@router.post("/test-files", response_model=FileResponseItem, status_code=status.HTTP_201_CREATED)
async def add_test_file(
    request: Request,
    name: str = Query(..., min_length=1, max_length=200),
    project: Project = Depends(_project),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FileResponseItem:
    """A file that tests may upload to the website. The body is the file itself."""
    try:
        path = save_test_file(project.id, name, await receive(request, MAX_FILE_BYTES))
    except TestFileError as exc:
        raise _bad_request(exc) from exc
    _audit(db, current_user, project, "test_file.added", "test_file", path.name)
    db.commit()
    return FileResponseItem(name=path.name, size_bytes=path.stat().st_size)


@router.patch("/test-files", response_model=FileResponseItem)
def describe_test_file(
    payload: FileNote,
    name: str = Query(..., min_length=1, max_length=200),
    project: Project = Depends(_project),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> FileResponseItem:
    """Says what a file is, so that the right test uses it. An empty note removes it."""
    path = find_test_file(project.id, name)
    if path is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found")
    note = hide_passwords(" ".join(payload.note.split()))[0]
    others = {k: v for k, v in (project.test_file_notes or {}).items() if k != path.name}
    project.test_file_notes = {**others, path.name: note} if note else others
    _audit(db, current_user, project, "test_file.described", "test_file", path.name)
    db.commit()
    return FileResponseItem(name=path.name, size_bytes=path.stat().st_size, note=note or None)


@router.delete("/test-files", status_code=status.HTTP_204_NO_CONTENT)
def delete_test_file(
    name: str = Query(..., min_length=1, max_length=200),
    project: Project = Depends(_project),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    path = find_test_file(project.id, name)
    if path is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found")
    path.unlink(missing_ok=True)
    project.test_file_notes = {k: v for k, v in (project.test_file_notes or {}).items() if k != path.name}
    _audit(db, current_user, project, "test_file.deleted", "test_file", path.name)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Code from GitHub ----------------------------------------------------------------------------


@router.post("/code/github", response_model=GitHubImported, status_code=status.HTTP_201_CREATED)
async def import_from_github(
    payload: GitHubImport,
    project: Project = Depends(_project),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> GitHubImported:
    """Fetches a public repository. The answer is used like that of an upload: the analysis is started separately."""
    upload_id = new_upload_id()
    path = upload_path(project.id, upload_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        source_name = await run_in_threadpool(download, payload.address, path)
    except CodeSourceError as exc:
        raise _bad_request(exc) from exc
    _audit(db, current_user, project, "code.downloaded", "code", source_name)
    db.commit()
    return GitHubImported(upload_id=upload_id, size_bytes=path.stat().st_size, source_name=source_name)


# --- Sharing -------------------------------------------------------------------------------------


@router.get("/members", response_model=list[MemberResponse])
def list_members(project: Project = Depends(_project), db: Session = Depends(get_db)) -> list[MemberResponse]:
    members = db.query(ProjectMember).filter(ProjectMember.project_id == project.id).order_by(ProjectMember.id)
    people = [(project.owner, True), *((m.user, False) for m in members)]
    return [MemberResponse(user_id=u.id, email=u.email, name=u.full_name, is_owner=owner) for u, owner in people]


@router.post("/members", response_model=MemberResponse, status_code=status.HTTP_201_CREATED)
def add_member(
    payload: MemberAdd, project: Project = Depends(_project), current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> MemberResponse:
    verify_project_owner(project, current_user)
    user = db.query(User).filter(User.email == payload.email.strip().lower(), User.is_active.is_(True)).first()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Nobody with this email has an account here. Ask them to register first.")
    if user.id == project.owner_id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This is the owner of the project.")
    if db.query(ProjectMember.id).filter(ProjectMember.project_id == project.id, ProjectMember.user_id == user.id).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="The project is already shared with this person.")
    db.add(ProjectMember(project_id=project.id, user_id=user.id))
    _audit(db, current_user, project, "member.added", "user", user.email, user.id)
    db.commit()
    return MemberResponse(user_id=user.id, email=user.email, name=user.full_name, is_owner=False)


@router.delete("/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(
    user_id: int, project: Project = Depends(_project), current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> Response:
    """The owner removes anyone; a member can leave."""
    if user_id != current_user.id:
        verify_project_owner(project, current_user)
    member = db.query(ProjectMember).filter(ProjectMember.project_id == project.id, ProjectMember.user_id == user_id).first()
    if member is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="The project is not shared with this person.")
    _audit(db, current_user, project, "member.removed", "user", member.user.email, user_id)
    db.delete(member)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
