"""Conversations: one place to set up, explore, plan, run and understand tests."""
import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy import exists
from sqlalchemy.orm import Session

from app.api.uploads import receive_document
from app.database.session import get_db
from app.models.chat import ChatSession
from app.models.execution import TestResult
from app.models.job import BackgroundJob
from app.models.project import Project
from app.models.test_case import TestCase
from app.models.user import User
from app.schemas.chat import (
    ApplyPlan,
    ChatMessageResponse,
    ChatModel,
    ChatSessionResponse,
    ChatSessionSummary,
    ChatStart,
    ChatText,
    CodeAttached,
    LiveStep,
    ProjectDraft,
)
from app.schemas.job import BackgroundJobResponse
from app.security.access_control import get_current_user, record_audit_event, verify_project_access
from app.services import ai_models
from app.services import chat_agent as agent
from app.services.failure_triage import failed_results
from app.services.live_view import picture_version, read_picture, read_status, status_version, watch
from app.services.project_context import add_requirement, requirements
from app.services.requirement_documents import MAX_DOCUMENTS, DocumentError

router = APIRouter(prefix="/api/v1/chat", tags=["chat"])


def _session(session_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> ChatSession:
    session = db.get(ChatSession, session_id)
    if session is None or session.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    if session.project is not None:
        verify_project_access(session.project, current_user)
    return session


def _with_project(session: ChatSession = Depends(_session)) -> ChatSession:
    if session.project_id is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Create the project first.")
    return session


def _summary(db: Session, session: ChatSession) -> dict:
    return {
        "id": session.id,
        "project_id": session.project_id,
        "project_name": session.project.name if session.project else None,
        "title": session.title,
        "status": agent.status_of(session),
        "activity": agent.activity_of(db, session),
        "created_at": session.created_at,
        "updated_at": session.updated_at,
    }


def _documents(db: Session, session: ChatSession) -> list[dict]:
    """Those of the project; before there is one, those that wait in the conversation."""
    if session.project_id is not None:
        return [{"name": d.name, "chars": len(d.text), "cut": d.is_cut} for d in requirements(db, session.project_id)]
    return [{"name": d["name"], "chars": len(d["text"]), "cut": bool(d.get("cut"))} for d in session.documents or []]


def _whole(db: Session, session: ChatSession) -> ChatSessionResponse:
    db.commit()
    db.refresh(session)
    state = session.state or {}
    ids = {*(state.get("jobs") or []), *([state["crawl_job"]] if state.get("crawl_job") else [])}
    jobs = db.query(BackgroundJob).filter(BackgroundJob.id.in_(ids)).order_by(BackgroundJob.id).all() if ids else []
    proposed = state.get("proposed") or []
    if proposed:  # some may have been deleted or have run from another page
        proposed = [i for (i,) in db.query(TestCase.id).filter(TestCase.id.in_(proposed), TestCase.approval_status != "rejected", ~exists().where(TestResult.test_case_id == TestCase.id)).order_by(TestCase.id)]
        if not proposed:
            agent._set(session, proposed=[])
            db.commit()
            db.refresh(session)
    finished = not state.get("runs_open") and not state.get("looked_at")
    return ChatSessionResponse(
        **_summary(db, session),
        messages=[ChatMessageResponse.model_validate(m) for m in session.messages],
        waiting_for=agent.waiting_for(session),
        draft=state.get("draft"),
        thinking=agent.is_thinking(session),
        jobs=[BackgroundJobResponse.model_validate(j) for j in jobs],
        crawl_job_id=state.get("crawl_job"),
        proposed_ids=proposed,
        ready_ids=state.get("ready") or [],
        run_ids=state.get("runs") or [],
        failed_count=len(failed_results(db, state.get("runs") or [])) if finished else 0,
        documents=_documents(db, session),
        ai_model=state.get("ai_model") if session.project_id is None else None,
    )


@router.get("/sessions", response_model=list[ChatSessionSummary])
def list_sessions(
    project_id: int | None = Query(default=None, ge=1),
    limit: int = Query(default=30, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    query = db.query(ChatSession).filter(ChatSession.user_id == current_user.id)
    if project_id is not None:
        query = query.filter(ChatSession.project_id == project_id)
    return [_summary(db, s) for s in query.order_by(ChatSession.updated_at.desc(), ChatSession.id.desc()).limit(limit)]


def _usable(model_id: str | None) -> str | None:
    if model_id and not ai_models.usable(model_id):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=ai_models.NOT_AVAILABLE)
    return model_id or None


@router.post("/sessions", response_model=ChatSessionResponse, status_code=status.HTTP_201_CREATED)
def start_session(payload: ChatStart, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> ChatSessionResponse:
    project = None
    if payload.project_id is not None:
        project = db.get(Project, payload.project_id)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
        verify_project_access(project, current_user)
    return _whole(db, agent.start(db, current_user, payload.text, project, _usable(payload.ai_model)))


@router.get("/sessions/{session_id}", response_model=ChatSessionResponse)
def get_session(session: ChatSession = Depends(_session), db: Session = Depends(get_db)) -> ChatSessionResponse:
    agent.follow_jobs(db, session.id)
    return _whole(db, session)


@router.patch("/sessions/{session_id}", response_model=ChatSessionResponse)
def switch_model(payload: ChatModel, session: ChatSession = Depends(_session), db: Session = Depends(get_db)) -> ChatSessionResponse:
    """Before there is a project. Afterwards the model is a setting of the project."""
    if session.project_id is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="The project has its own AI model. Change it there.")
    agent._set(session, ai_model=_usable(payload.ai_model))
    return _whole(db, session)


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_session(session: ChatSession = Depends(_session), db: Session = Depends(get_db)) -> Response:
    """Deletes the conversation only. The project, its tests and results stay."""
    db.delete(session)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _conflict(exc: agent.ChatError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


@router.post("/sessions/{session_id}/messages", response_model=ChatSessionResponse)
def send_message(payload: ChatText, session: ChatSession = Depends(_session), db: Session = Depends(get_db)) -> ChatSessionResponse:
    try:
        agent.message(db, session, payload.text)
    except agent.ChatError as exc:
        raise _conflict(exc) from exc
    return _whole(db, session)


@router.post("/sessions/{session_id}/stop", response_model=ChatSessionResponse)
def stop_answer(session: ChatSession = Depends(_session), db: Session = Depends(get_db)) -> ChatSessionResponse:
    """Stops the answer that is being written. Jobs go on; they have their own stop."""
    agent.stop_answer(db, session)
    return _whole(db, session)


@router.post("/sessions/{session_id}/create-project", response_model=ChatSessionResponse)
def create_project(
    payload: ProjectDraft,
    session: ChatSession = Depends(_session),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChatSessionResponse:
    try:
        agent.create_project(db, session, current_user, payload)
    except agent.ChatError as exc:
        raise _conflict(exc) from exc
    return _whole(db, session)


@router.post("/sessions/{session_id}/account", response_model=ChatSessionResponse)
def answer_account(added: bool = Query(...), session: ChatSession = Depends(_with_project), db: Session = Depends(get_db)) -> ChatSessionResponse:
    """The login itself is saved with the login profile endpoints, never in the conversation."""
    try:
        agent.account_answered(db, session, added)
    except agent.ChatError as exc:
        raise _conflict(exc) from exc
    return _whole(db, session)


@router.post("/sessions/{session_id}/login", response_model=ChatSessionResponse)
def login_added(session: ChatSession = Depends(_with_project), db: Session = Depends(get_db)) -> ChatSessionResponse:
    """A login was saved with the login profile endpoints: log in with it and go on with what waited for it."""
    try:
        agent.login_added(db, session)
    except agent.ChatError as exc:
        raise _conflict(exc) from exc
    return _whole(db, session)


@router.post("/sessions/{session_id}/plan", response_model=ChatSessionResponse)
def apply_plan(payload: ApplyPlan, session: ChatSession = Depends(_with_project), db: Session = Depends(get_db)) -> ChatSessionResponse:
    try:
        agent.apply_plan(db, session, payload.test_case_ids, run=payload.run, confirm_destructive=payload.confirm_destructive)
    except agent.ChatError as exc:
        raise _conflict(exc) from exc
    return _whole(db, session)


@router.delete("/sessions/{session_id}/plan", response_model=ChatSessionResponse)
def leave_plan(session: ChatSession = Depends(_with_project), db: Session = Depends(get_db)) -> ChatSessionResponse:
    """Not now: the tests stay in the project."""
    agent._set(session, proposed=[])
    agent.say(session, "The new tests stay in the test plan. Write /run when they should run.")
    return _whole(db, session)


@router.post("/sessions/{session_id}/run", response_model=ChatSessionResponse)
def start_ready_run(session: ChatSession = Depends(_with_project), db: Session = Depends(get_db)) -> ChatSessionResponse:
    """Yes to "Ready to run N tests". Only approved tests that change nothing are ever in that question."""
    if not (session.state or {}).get("ready"):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="No run is waiting for you.")
    agent.start_ready(db, session)
    return _whole(db, session)


@router.delete("/sessions/{session_id}/run", response_model=ChatSessionResponse)
def leave_ready_run(session: ChatSession = Depends(_with_project), db: Session = Depends(get_db)) -> ChatSessionResponse:
    agent._set(session, ready=[])
    agent.say(session, "Fine, nothing runs. Write /run when you want it.")
    return _whole(db, session)


@router.post("/sessions/{session_id}/failures", response_model=ChatSessionResponse)
def look_at_failures(session: ChatSession = Depends(_with_project), db: Session = Depends(get_db)) -> ChatSessionResponse:
    if agent.is_thinking(session):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="I am already looking.")
    agent.explain_failures(db, session)
    return _whole(db, session)


@router.post("/sessions/{session_id}/code", response_model=ChatSessionResponse)
def attach_code(payload: CodeAttached, session: ChatSession = Depends(_with_project), db: Session = Depends(get_db)) -> ChatSessionResponse:
    agent.analyse_code(db, session, payload.upload_id, payload.source_name, payload.use_ai)
    return _whole(db, session)


@router.post("/sessions/{session_id}/documents", response_model=ChatSessionResponse, status_code=status.HTTP_201_CREATED)
async def attach_document(
    request: Request,
    name: str = Query(..., min_length=1, max_length=200),
    session: ChatSession = Depends(_session),
    db: Session = Depends(get_db),
) -> ChatSessionResponse:
    """The body is the file itself."""
    try:
        document = await receive_document(request, name)
        if session.project_id is not None:
            add_requirement(db, session.project_id, document)
            record_audit_event(
                db, user_id=session.user_id, project_id=session.project_id, action="document.added", entity_type="project_document",
                metadata={"name": document["name"]},
            )
        else:
            others = [d for d in session.documents or [] if d["name"] != document["name"]]
            if len(others) >= MAX_DOCUMENTS:
                raise DocumentError(f"A conversation can hold {MAX_DOCUMENTS} documents.")
            session.documents = [*others, document]
    except DocumentError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    agent.say(session, f"Document attached: {document['name']}", role="user")
    agent.say(
        session,
        "I will use it for every test I write from now on, so the tests check what the product should do."
        + (" It is long, so I read the first 20,000 characters." if document["cut"] else ""),
    )
    return _whole(db, session)


def _job(job_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> BackgroundJob:
    job = db.get(BackgroundJob, job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No picture yet")
    verify_project_access(job.project, current_user)
    return job


LIVE_WAIT_S = 4.0  # less than live_view.WATCHED_S, so a page that waits still counts as watching
LIVE_FILM_S = 25.0


def _live_job(job: BackgroundJob = Depends(_job), db: Session = Depends(get_db)) -> int:
    """Its id. The database connection goes back before the request waits."""
    job_id = job.id
    db.close()
    return job_id


async def _news(version: Callable[[], str | None], after: str | None) -> str | None:
    """The version, as soon as it is another one than `after`; None when nothing new came in time."""
    until = time.monotonic() + LIVE_WAIT_S
    while True:
        now = version()
        if after is None or (now is not None and now != after):
            return now
        if time.monotonic() >= until:
            return None
        await asyncio.sleep(0.02)


@router.get("/jobs/{job_id}/live-view", response_class=Response)
def live_view(job: BackgroundJob = Depends(_job)) -> Response:
    """What the browser of the exploration or the test run shows, as a small picture."""
    picture = read_picture(job.id)
    if picture is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No picture yet")
    return Response(picture, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.get("/jobs/{job_id}/live-film", response_class=StreamingResponse)
async def live_film(job_id: int = Depends(_live_job)) -> StreamingResponse:
    """The pictures of a test run, each as soon as it is there.

    Each one is a line of JSON, `{"size": bytes, "test_case_id": id}`, followed by that many bytes of JPEG. The answer
    ends after LIVE_FILM_S and the page asks again, so that the access is checked again too.
    """

    async def pictures() -> AsyncIterator[bytes]:
        until, before = time.monotonic() + LIVE_FILM_S, "0"
        while time.monotonic() < until:
            await asyncio.to_thread(watch, job_id)  # also while nothing changes
            version = await _news(lambda: picture_version(job_id), before)
            picture = await asyncio.to_thread(read_picture, job_id) if version else None
            if picture is None:
                continue
            before = version
            shown = await asyncio.to_thread(read_status, job_id)
            head = {"size": len(picture), "test_case_id": (shown or {}).get("test_case_id")}
            yield json.dumps(head).encode() + b"\n" + picture

    # A proxy in front of the app, such as nginx, must not collect the pictures first.
    return StreamingResponse(pictures(), media_type="application/octet-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.get("/jobs/{job_id}/live-step", response_model=LiveStep | None)
async def live_step(after: str | None = Query(default=None, max_length=30), job_id: int = Depends(_live_job)) -> dict | None:
    """The test and the step that the picture shows, or the test that comes next. With `after` it waits for something new."""
    version = await _news(lambda: status_version(job_id), after)
    shown = await asyncio.to_thread(read_status, job_id) if version else None
    return {**shown, "version": version} if shown else None
