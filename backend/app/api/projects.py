from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.automation.auth_manager import AuthManager
from app.config import settings
from app.database.session import get_db
from app.models.project import Project
from app.models.user import User
from app.schemas.project import ProjectCreate, ProjectResponse, ProjectUpdate
from app.security.access_control import get_current_user, record_audit_event, verify_project_access
from app.security.target_validation import (
    extract_hostname,
    normalize_allowed_domains,
    normalize_url_for_comparison,
    validate_target_url,
)

router = APIRouter(prefix="/api/v1/projects", tags=["projects"])


def _same_url(left: str | None, right: str | None) -> bool:
    if left is None or right is None:
        return left is right
    try:
        return normalize_url_for_comparison(left) == normalize_url_for_comparison(right)
    except ValueError:
        # A stored legacy value may be unparsable; treat any difference as a change.
        return left == right


def _same_domains(stored: list[Any] | None, validated: list[str]) -> bool:
    return {str(d).strip().lower().removesuffix(".") for d in stored or []} == set(validated)


def _apply_target_config(project: Project, payload: ProjectUpdate) -> None:
    """Validate and apply target settings, revoking verification if they effectively change."""
    allow_local = settings.ALLOW_LOCAL_TARGETS
    supplied = payload.model_fields_set

    domains = project.allowed_domains
    domains_changed = False
    if payload.allowed_domains is not None:
        domains = normalize_allowed_domains(payload.allowed_domains, allow_local=allow_local)
        domains_changed = not _same_domains(project.allowed_domains, domains)

    base_url = project.base_url
    if payload.base_url is not None or domains_changed:
        base_url = validate_target_url(
            payload.base_url if payload.base_url is not None else project.base_url,
            allowed_domains=domains,
            allow_local=allow_local,
        )

    # An explicit null clears api_base_url; an omitted field keeps the stored value.
    api_base_url = payload.api_base_url if "api_base_url" in supplied else project.api_base_url
    if api_base_url is not None and ("api_base_url" in supplied or domains_changed):
        api_base_url = validate_target_url(
            api_base_url, allowed_domains=domains, allow_local=allow_local
        )

    base_changed = not _same_url(project.base_url, base_url)
    api_changed = not _same_url(project.api_base_url, api_base_url)
    project.base_url = base_url
    project.api_base_url = api_base_url
    project.allowed_domains = domains

    if base_changed or api_changed or domains_changed:
        project.target_verified = False
        project.verification_token = None
        # Write both columns even if already cleared in memory, so a verification committed
        # concurrently for the old configuration cannot survive this update.
        flag_modified(project, "target_verified")
        flag_modified(project, "verification_token")


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
def create_project(
    payload: ProjectCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Project:
    allowed_domains = normalize_allowed_domains(
        payload.allowed_domains or [extract_hostname(payload.base_url)],
        allow_local=settings.ALLOW_LOCAL_TARGETS,
    )
    validated_base = validate_target_url(
        payload.base_url,
        allowed_domains=allowed_domains,
        allow_local=settings.ALLOW_LOCAL_TARGETS,
    )
    validated_api_base = None
    if payload.api_base_url is not None:
        validated_api_base = validate_target_url(
            payload.api_base_url,
            allowed_domains=allowed_domains,
            allow_local=settings.ALLOW_LOCAL_TARGETS,
        )

    project = Project(
        owner_id=current_user.id,
        name=payload.name,
        base_url=validated_base,
        api_base_url=validated_api_base,
        swagger_url=payload.swagger_url,
        allowed_domains=allowed_domains,
        environment_type=payload.environment_type,
        signup_email=payload.signup_email,
        target_verified=False,
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    record_audit_event(
        db,
        user_id=current_user.id,
        project_id=project.id,
        action="project.created",
        entity_type="project",
        entity_id=project.id,
    )
    db.commit()
    return project


@router.get("", response_model=list[ProjectResponse])
def list_projects(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[Project]:
    query = db.query(Project)
    if current_user.role != "admin":
        query = query.filter(Project.owner_id == current_user.id)
    return query.order_by(Project.id.desc()).all()


@router.get("/{project_id}", response_model=ProjectResponse)
def get_project(
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Project:
    project = db.query(Project).filter(Project.id == project_id).first()
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    return verify_project_access(project, current_user)


@router.patch("/{project_id}", response_model=ProjectResponse)
def update_project(
    project_id: int,
    payload: ProjectUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Project:
    project = db.query(Project).filter(Project.id == project_id).first()
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    verify_project_access(project, current_user)

    _apply_target_config(project, payload)
    if payload.name is not None:
        project.name = payload.name
    if payload.swagger_url is not None:
        project.swagger_url = payload.swagger_url
    if payload.environment_type is not None:
        project.environment_type = payload.environment_type
    if "signup_email" in payload.model_fields_set:  # an explicit null clears it
        project.signup_email = payload.signup_email
    if payload.auto_run_new_tests is not None and payload.auto_run_new_tests != project.auto_run_new_tests:
        project.auto_run_new_tests = payload.auto_run_new_tests
        # Switching it on approves future tests in advance, so it is recorded like an approval.
        record_audit_event(
            db,
            user_id=current_user.id,
            project_id=project.id,
            action="project.auto_run_new_tests",
            entity_type="project",
            entity_id=project.id,
            metadata={"enabled": payload.auto_run_new_tests},
        )

    db.commit()
    db.refresh(project)
    return project


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    project = db.query(Project).filter(Project.id == project_id).first()
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    verify_project_access(project, current_user)
    for profile in project.auth_profiles:
        AuthManager(db).release_profile(profile)
    db.delete(project)
    db.commit()
