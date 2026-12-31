"""A browser inside the app in which a person logs in to the tested website."""
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import SecretStr
from sqlalchemy.orm import Session

from app.automation import live_login
from app.automation.auth_manager import find_project_profile
from app.config import settings
from app.database.session import get_db
from app.models.auth_profile import AuthProfile
from app.models.project import Project
from app.models.user import User
from app.schemas.live_login import LiveEvents, LiveLoginStart, LiveLoginState
from app.security.access_control import get_current_user, verify_project_access

router = APIRouter(prefix="/api/v1/projects/{project_id}/live-login", tags=["authentication"])

WAIT_S = 4.0


def _project(project_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    verify_project_access(project, current_user)
    return project


def _login(login_id: str, project: Project = Depends(_project), current_user: User = Depends(get_current_user)) -> live_login.LiveLogin:
    login = live_login.find(login_id, user_id=current_user.id, project_id=project.id)
    if login is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="This browser is closed.")
    return login


@router.post("", response_model=LiveLoginState, status_code=status.HTTP_201_CREATED)
def open_browser(
    payload: LiveLoginStart, project: Project = Depends(_project), current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    profile = db.get(AuthProfile, payload.profile_id) if payload.profile_id else find_project_profile(db, project.id)
    if payload.profile_id and (profile is None or profile.project_id != project.id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Auth profile not found")
    if profile is not None and profile.module_type != "frontend":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Only website logins can be made by hand.")
    try:
        login = live_login.start(user_id=current_user.id, project=project, profile=profile, allow_local=settings.ALLOW_LOCAL_TARGETS)
    except live_login.LiveLoginError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return login.look(-1, 0)


@router.get("/{login_id}", response_model=LiveLoginState)
def look(
    response: Response, after: int = Query(default=-1), login: live_login.LiveLogin = Depends(_login), db: Session = Depends(get_db)
) -> dict:
    """Answers as soon as something is newer than `after`, at the latest after a few seconds."""
    db.close()  # waiting must not hold a connection to the database
    response.headers["Cache-Control"] = "no-store"
    return login.look(after, WAIT_S)


@router.post("/{login_id}/events", status_code=status.HTTP_204_NO_CONTENT)
def pass_on(payload: LiveEvents, login: live_login.LiveLogin = Depends(_login)) -> Response:
    for event in payload.events:
        login.send({k: v.get_secret_value() if isinstance(v, SecretStr) else v for k, v in event.model_dump().items()})
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{login_id}/save", status_code=status.HTTP_204_NO_CONTENT)
def save(login: live_login.LiveLogin = Depends(_login)) -> Response:
    """The person says that the login is finished. What came of it is in the state."""
    login.send({"type": "save"})
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/{login_id}", status_code=status.HTTP_204_NO_CONTENT)
def close(login: live_login.LiveLogin = Depends(_login)) -> Response:
    login.send({"type": "close"})
    return Response(status_code=status.HTTP_204_NO_CONTENT)
