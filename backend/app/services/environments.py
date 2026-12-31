"""The environments of a project: one website under several addresses, such as staging and live.

The project's own addresses are its default environment, and everything runs there. The others wait in
project_environments with the logins that belong to them; "make default" swaps the two.
"""
from sqlalchemy.orm import Session

from app.automation.auth_manager import AuthManager
from app.models.auth_profile import AuthProfile
from app.models.execution import TestRun
from app.models.job import BackgroundJob
from app.models.project import Project
from app.models.project_extras import ProjectEnvironment
from app.schemas.environment import EnvironmentResponse
from app.security.credential_vault import decrypt_credentials

MAX_ENVIRONMENTS = 10
_FIELDS = ("base_url", "api_base_url", "swagger_url", "allowed_domains", "environment_type")
_ACTIVE = ("queued", "running")


class ProjectEnvironmentError(ValueError):
    """Shown to the user as it is."""


def _logins(db: Session, project_id: int) -> list[AuthProfile]:
    return db.query(AuthProfile).filter(AuthProfile.project_id == project_id).order_by(AuthProfile.id).all()


def _login_kind(profiles: list[AuthProfile]) -> str | None:
    """Of the login that is used: the newest one for the website."""
    used = [p for p in profiles if p.module_type == "frontend"]
    if not used:
        return None
    return "password" if decrypt_credentials(used[-1].encrypted_credentials).get("password") else "live"


def _response(source: Project | ProjectEnvironment, name: str, logins: list[AuthProfile], env_id: int | None) -> EnvironmentResponse:
    return EnvironmentResponse(
        id=env_id, name=name, is_default=env_id is None, login=_login_kind(logins), **{f: getattr(source, f) for f in _FIELDS}
    )


def of_project(db: Session, project_id: int) -> list[ProjectEnvironment]:
    return db.query(ProjectEnvironment).filter(ProjectEnvironment.project_id == project_id).order_by(ProjectEnvironment.id).all()


def list_environments(db: Session, project: Project) -> list[EnvironmentResponse]:
    logins = _logins(db, project.id)
    return [
        _response(project, project.environment_name, [p for p in logins if p.is_active], None),
        *(_response(e, e.name, [p for p in logins if p.id in e.login_ids], e.id) for e in of_project(db, project.id)),
    ]


def check_name(db: Session, project: Project, name: str, env_id: int | None) -> None:
    """env_id: the environment that gets the name; None for the default one."""
    taken = [e.name for e in of_project(db, project.id) if e.id != env_id] + ([project.environment_name] if env_id is not None else [])
    if name.casefold() in (t.casefold() for t in taken):
        raise ProjectEnvironmentError(f"There is already an environment called {name}.")


def make_default(db: Session, project: Project, env: ProjectEnvironment) -> dict[str, object]:
    """Swaps the names, logins and kinds. Returns the addresses the project gets; the caller checks and applies them."""
    busy = (
        db.query(BackgroundJob.id).filter(BackgroundJob.project_id == project.id, BackgroundJob.status.in_(_ACTIVE)).first()
        or db.query(TestRun.id).filter(TestRun.project_id == project.id, TestRun.status.in_(_ACTIVE)).first()
    )
    if busy:
        raise ProjectEnvironmentError("Something is still running for this project. Change the default environment when it is done.")
    logins = _logins(db, project.id)
    before, after = {f: getattr(project, f) for f in _FIELDS}, {f: getattr(env, f) for f in _FIELDS}
    used, waiting = [p.id for p in logins if p.is_active], set(env.login_ids)
    for profile in logins:
        profile.is_active = profile.id in waiting
    old_name, project.environment_name = project.environment_name, env.name
    env.name, env.login_ids = old_name, used
    for field, value in before.items():
        setattr(env, field, value)
    project.environment_type, project.swagger_url = str(after["environment_type"]), after["swagger_url"]
    return {f: after[f] for f in ("base_url", "api_base_url", "allowed_domains")}


def delete_environment(db: Session, env: ProjectEnvironment) -> None:
    """Its logins go too: nothing else uses them."""
    for profile in _logins(db, env.project_id):
        if profile.id in env.login_ids and not profile.is_active:
            AuthManager(db).release_profile(profile)
            db.delete(profile)
    db.delete(env)
