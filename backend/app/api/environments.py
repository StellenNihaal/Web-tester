"""The environments of a project. See app/services/environments.py for how the default one works."""
from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.api.project_home import _audit, _project
from app.api.projects import _apply_target_config, checked_addresses
from app.database.session import get_db
from app.models.project import Project
from app.models.project_extras import ProjectEnvironment
from app.models.user import User
from app.schemas.environment import EnvironmentResponse, EnvironmentWrite
from app.schemas.project import ProjectResponse, ProjectUpdate
from app.security.access_control import get_current_user
from app.services.environments import (
    MAX_ENVIRONMENTS,
    ProjectEnvironmentError,
    check_name,
    delete_environment,
    list_environments,
    make_default,
    of_project,
)

router = APIRouter(prefix="/api/v1/projects/{project_id}/environments", tags=["environments"])


def _environment(env_id: int, project: Project = Depends(_project), db: Session = Depends(get_db)) -> ProjectEnvironment:
    env = db.get(ProjectEnvironment, env_id)
    if env is None or env.project_id != project.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Environment not found")
    return env


def _conflict(exc: ProjectEnvironmentError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


def _fill(db: Session, project: Project, env: ProjectEnvironment, payload: EnvironmentWrite) -> None:
    try:
        check_name(db, project, payload.name, env.id or 0)
    except ProjectEnvironmentError as exc:
        raise _conflict(exc) from exc
    env.name, env.environment_type, env.swagger_url = payload.name, payload.environment_type, payload.swagger_url
    env.base_url, env.api_base_url, env.allowed_domains = checked_addresses(payload.base_url, payload.api_base_url, payload.allowed_domains)


@router.get("", response_model=list[EnvironmentResponse])
def get_environments(project: Project = Depends(_project), db: Session = Depends(get_db)) -> list[EnvironmentResponse]:
    """The default one first."""
    return list_environments(db, project)


@router.post("", response_model=list[EnvironmentResponse], status_code=status.HTTP_201_CREATED)
def add_environment(
    payload: EnvironmentWrite, project: Project = Depends(_project), user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> list[EnvironmentResponse]:
    if len(of_project(db, project.id)) + 1 >= MAX_ENVIRONMENTS:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"A project can have {MAX_ENVIRONMENTS} environments.")
    env = ProjectEnvironment(project_id=project.id, login_ids=[])
    _fill(db, project, env, payload)
    db.add(env)
    db.flush()
    _audit(db, user, project, "environment.added", "project_environment", env.name, env.id)
    db.commit()
    return list_environments(db, project)


@router.patch("/{env_id}", response_model=list[EnvironmentResponse])
def change_environment(
    payload: EnvironmentWrite,
    env: ProjectEnvironment = Depends(_environment),
    project: Project = Depends(_project),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[EnvironmentResponse]:
    """The default environment is changed with PATCH /projects/{id}."""
    _fill(db, project, env, payload)
    _audit(db, user, project, "environment.changed", "project_environment", env.name, env.id)
    db.commit()
    return list_environments(db, project)


@router.post("/{env_id}/default", response_model=ProjectResponse)
def use_environment(
    env: ProjectEnvironment = Depends(_environment),
    project: Project = Depends(_project),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Project:
    """From now on everything runs there."""
    db.refresh(project, with_for_update=True)
    try:
        addresses = make_default(db, project, env)
    except ProjectEnvironmentError as exc:
        raise _conflict(exc) from exc
    _apply_target_config(project, ProjectUpdate.model_validate(addresses))
    _audit(db, user, project, "environment.default", "project_environment", project.environment_name)
    db.commit()
    db.refresh(project)
    return project


@router.delete("/{env_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_environment(
    env: ProjectEnvironment = Depends(_environment),
    project: Project = Depends(_project),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    _audit(db, user, project, "environment.deleted", "project_environment", env.name, env.id)
    delete_environment(db, env)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
