from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.config import settings
from app.database.session import get_db
from app.models.project import Project
from app.models.user import User
from app.schemas.project import ProjectCreate, ProjectResponse, ProjectUpdate
from app.security.access_control import get_current_user, record_audit_event, verify_project_access
from app.security.target_validation import extract_hostname, validate_target_url

router = APIRouter(prefix="/api/v1/projects", tags=["projects"])


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
def create_project(
    payload: ProjectCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Project:
    hostname = extract_hostname(payload.base_url)
    allowed_domains = payload.allowed_domains or [hostname]

    validated_base = validate_target_url(
        payload.base_url,
        allowed_domains=allowed_domains,
        allow_local=settings.ALLOW_LOCAL_TARGETS,
    )

    project = Project(
        owner_id=current_user.id,
        name=payload.name,
        base_url=validated_base,
        api_base_url=payload.api_base_url,
        swagger_url=payload.swagger_url,
        allowed_domains=allowed_domains,
        environment_type=payload.environment_type,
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

    new_domains = payload.allowed_domains if payload.allowed_domains is not None else project.allowed_domains
    if payload.base_url is not None:
        project.base_url = validate_target_url(
            payload.base_url,
            allowed_domains=new_domains,
            allow_local=settings.ALLOW_LOCAL_TARGETS,
        )
    if payload.allowed_domains is not None:
        project.allowed_domains = payload.allowed_domains
    if payload.name is not None:
        project.name = payload.name
    if payload.api_base_url is not None:
        project.api_base_url = payload.api_base_url
    if payload.swagger_url is not None:
        project.swagger_url = payload.swagger_url
    if payload.environment_type is not None:
        project.environment_type = payload.environment_type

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
    db.delete(project)
    db.commit()
