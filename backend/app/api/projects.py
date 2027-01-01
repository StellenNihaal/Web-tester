import shutil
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
from app.schemas.project_home import ProjectListFacts
from app.security.access_control import (
    get_current_user,
    record_audit_event,
    usable_projects,
    verify_project_access,
    verify_project_owner,
)
from app.security.target_validation import (
    extract_hostname,
    normalize_allowed_domains,
    normalize_url_for_comparison,
    validate_target_url,
)
from app.services import ai_models
from app.services.code_source import project_folder
from app.services.environments import ProjectEnvironmentError, check_name
from app.services.project_overview import list_facts
from app.services.requirement_documents import hide_passwords
from app.services.test_files import delete_test_files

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


def checked_addresses(base_url: str, api_base_url: str | None, domains: list[str] | None) -> tuple[str, str | None, list[str]]:
    """The website, the API and the allowed domains, each checked. Without domains: the hosts of the two addresses."""
    allow_local = settings.ALLOW_LOCAL_TARGETS
    hosts = [extract_hostname(a) for a in (base_url, api_base_url) if a]
    allowed = normalize_allowed_domains(domains or list(dict.fromkeys(hosts)), allow_local=allow_local)
    base = validate_target_url(base_url, allowed_domains=allowed, allow_local=allow_local)
    api = validate_target_url(api_base_url, allowed_domains=allowed, allow_local=allow_local) if api_base_url else None
    return base, api, allowed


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
    return db.query(Project).filter(usable_projects(current_user)).order_by(Project.id.desc()).all()


@router.get("/list-facts", response_model=list[ProjectListFacts])
def get_list_facts(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ProjectListFacts]:
    """Latest results, last activity and creator of every project the user can open."""
    return list_facts(db, db.query(Project).filter(usable_projects(current_user)).all(), current_user)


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
    if "extra_instructions" in payload.model_fields_set:
        text = (payload.extra_instructions or "").strip()
        project.extra_instructions = hide_passwords(text)[0] if text else None
        record_audit_event(
            db, user_id=current_user.id, project_id=project.id, action="project.extra_instructions", entity_type="project", entity_id=project.id
        )
    if "ai_model" in payload.model_fields_set and (payload.ai_model or None) != project.ai_model:
        if payload.ai_model and not ai_models.usable(payload.ai_model):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=ai_models.NOT_AVAILABLE)
        project.ai_model = payload.ai_model or None
        # From now on another company may read what the AI is given, so it is recorded.
        record_audit_event(
            db, user_id=current_user.id, project_id=project.id, action="project.ai_model", entity_type="project", entity_id=project.id,
            metadata={"model": project.ai_model, "label": ai_models.name_of(project.ai_model) if project.ai_model else "Automatic"},
        )
    if payload.login_once_per_run is not None:
        project.login_once_per_run = payload.login_once_per_run
    if payload.device is not None:
        project.device = payload.device
    if payload.environment_name is not None and payload.environment_name.strip():
        try:
            check_name(db, project, payload.environment_name.strip(), None)
        except ProjectEnvironmentError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        project.environment_name = payload.environment_name.strip()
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
    verify_project_owner(project, current_user)
    for profile in project.auth_profiles:
        AuthManager(db).release_profile(profile)
    db.delete(project)
    db.commit()
    shutil.rmtree(project_folder(project_id), ignore_errors=True)  # the analysed code
    delete_test_files(project_id)
