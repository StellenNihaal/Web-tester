from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.automation.auth_manager import AuthExecutionResult, AuthManager
from app.automation.manual_login import log_in_by_hand
from app.config import settings
from app.database.session import get_db
from app.models.auth_profile import AuthProfile
from app.models.project import Project
from app.models.user import User
from app.schemas.authentication import (
    AuthProfileResponse,
    AuthProfileUpdate,
    AuthTestRequest,
    AuthTestResponse,
    BackendAuthProfileCreate,
    FrontendAuthProfileCreate,
)
from app.security.access_control import get_current_user, record_audit_event, verify_project_access
from app.security.credential_vault import (
    decrypt_credentials,
    encrypt_credentials,
    mask_credentials,
)
from app.security.target_validation import validate_target_url

router = APIRouter(prefix="/api/v1/projects/{project_id}/auth-profiles", tags=["authentication"])


def _get_project_or_404(project_id: int, db: Session, current_user: User | None = None) -> Project:
    project = db.query(Project).filter(Project.id == project_id).first()
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    if current_user is not None:
        verify_project_access(project, current_user)
    return project


def _get_profile_or_404(project_id: int, profile_id: int, db: Session) -> AuthProfile:
    profile = (
        db.query(AuthProfile)
        .filter(AuthProfile.id == profile_id, AuthProfile.project_id == project_id)
        .first()
    )
    if profile is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Auth profile not found")
    return profile


def _to_response(profile: AuthProfile) -> AuthProfileResponse:
    decrypted = decrypt_credentials(profile.encrypted_credentials)
    return AuthProfileResponse(
        id=profile.id,
        project_id=profile.project_id,
        name=profile.name,
        module_type=profile.module_type,
        auth_type=profile.auth_type,
        login_url=profile.login_url,
        instructions=profile.instructions,
        masked_credentials=mask_credentials(decrypted),
        has_storage_state=bool(profile.storage_state_path),
        is_active=profile.is_active,
        created_at=profile.created_at,
        updated_at=profile.updated_at,
    )


@router.post("/frontend", response_model=AuthProfileResponse, status_code=status.HTTP_201_CREATED)
def create_frontend_auth_profile(
    project_id: int,
    payload: FrontendAuthProfileCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AuthProfileResponse:
    project = _get_project_or_404(project_id, db, current_user)
    validated_login_url = validate_target_url(
        payload.login_url,
        allowed_domains=project.allowed_domains,
        allow_local=settings.ALLOW_LOCAL_TARGETS,
    )
    encrypted = encrypt_credentials(payload.credentials.model_dump())

    profile = AuthProfile(
        project_id=project.id,
        name=payload.name,
        module_type="frontend",
        auth_type="form_login",
        login_url=validated_login_url,
        instructions=payload.instructions,
        encrypted_credentials=encrypted,
        is_active=True,
    )
    db.add(profile)
    db.commit()
    db.refresh(profile)
    return _to_response(profile)


@router.post("/backend", response_model=AuthProfileResponse, status_code=status.HTTP_201_CREATED)
def create_backend_auth_profile(
    project_id: int,
    payload: BackendAuthProfileCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AuthProfileResponse:
    project = _get_project_or_404(project_id, db, current_user)
    creds_dict = payload.credentials.model_dump()
    auth_type = creds_dict["auth_type"]

    if auth_type == "oauth2" and creds_dict.get("token_url"):
        creds_dict["token_url"] = validate_target_url(
            creds_dict["token_url"],
            allowed_domains=project.allowed_domains,
            allow_local=settings.ALLOW_LOCAL_TARGETS,
        )

    encrypted = encrypt_credentials(creds_dict)
    profile = AuthProfile(
        project_id=project.id,
        name=payload.name,
        module_type="backend",
        auth_type=auth_type,
        login_url=None,
        instructions=payload.instructions,
        encrypted_credentials=encrypted,
        is_active=True,
    )
    db.add(profile)
    db.commit()
    db.refresh(profile)
    return _to_response(profile)


@router.get("", response_model=list[AuthProfileResponse])
def list_auth_profiles(
    project_id: int,
    module_type: Optional[str] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[AuthProfileResponse]:
    _get_project_or_404(project_id, db, current_user)
    query = db.query(AuthProfile).filter(AuthProfile.project_id == project_id)
    if module_type:
        query = query.filter(AuthProfile.module_type == module_type.lower())
    profiles = query.order_by(AuthProfile.id.asc()).all()
    return [_to_response(p) for p in profiles]


@router.patch("/{profile_id}", response_model=AuthProfileResponse)
def update_auth_profile(
    project_id: int,
    profile_id: int,
    payload: AuthProfileUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AuthProfileResponse:
    project = _get_project_or_404(project_id, db, current_user)
    profile = _get_profile_or_404(project_id, profile_id, db)

    if payload.name is not None:
        profile.name = payload.name
    if payload.login_url is not None:
        profile.login_url = validate_target_url(
            payload.login_url,
            allowed_domains=project.allowed_domains,
            allow_local=settings.ALLOW_LOCAL_TARGETS,
        )
    if payload.instructions is not None:
        profile.instructions = payload.instructions
    if payload.is_active is not None:
        profile.is_active = payload.is_active
    if payload.credentials is not None:
        existing = decrypt_credentials(profile.encrypted_credentials)
        existing.update(payload.credentials)
        profile.encrypted_credentials = encrypt_credentials(existing)
        AuthManager(db).delete_storage_state(profile)
        profile.storage_state_path = None

    db.commit()
    db.refresh(profile)
    return _to_response(profile)


@router.delete("/{profile_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_auth_profile(
    project_id: int,
    profile_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    _get_project_or_404(project_id, db, current_user)
    profile = _get_profile_or_404(project_id, profile_id, db)
    AuthManager(db).release_profile(profile)
    db.delete(profile)
    db.commit()


@router.post("/{profile_id}/test", response_model=AuthTestResponse)
def test_auth_profile(
    project_id: int,
    profile_id: int,
    payload: AuthTestRequest = AuthTestRequest(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AuthTestResponse:
    project = _get_project_or_404(project_id, db, current_user)
    profile = _get_profile_or_404(project_id, profile_id, db)
    manager = AuthManager(db)

    try:
        if profile.module_type == "frontend":
            result = manager.authenticate_frontend(
                profile, project, allow_local=settings.ALLOW_LOCAL_TARGETS
            )
            # Behind a CAPTCHA only a login made by hand can work, so that one is tested.
            if not result.success and manager.session_works(
                profile, project, allow_local=settings.ALLOW_LOCAL_TARGETS
            ):
                result = AuthExecutionResult(True, "The saved login is still valid.", 200, profile.storage_state_path)
        else:
            result = manager.test_backend_auth(
                profile,
                project,
                test_url=payload.test_url,
                allow_local=settings.ALLOW_LOCAL_TARGETS,
            )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    return _to_test_response(profile, result)


@router.post("/{profile_id}/manual-login", response_model=AuthTestResponse)
def manual_login(
    project_id: int,
    profile_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AuthTestResponse:
    """Open a browser window on the API's own computer, where a person logs in. Answers when it is closed."""
    project = _get_project_or_404(project_id, db, current_user)
    profile = _get_profile_or_404(project_id, profile_id, db)
    if settings.APP_ENV == "production":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Logging in by hand works only on a local installation."
        )
    if profile.module_type != "frontend":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Only website logins can be made by hand.")
    result = log_in_by_hand(AuthManager(db), profile, project, allow_local=settings.ALLOW_LOCAL_TARGETS)
    record_audit_event(
        db,
        user_id=current_user.id,
        project_id=project.id,
        action="auth_profile.manual_login",
        entity_type="auth_profile",
        entity_id=profile.id,
        metadata={"success": result.success},
    )
    db.commit()
    return _to_test_response(profile, result)


def _to_test_response(profile: AuthProfile, result: AuthExecutionResult) -> AuthTestResponse:
    return AuthTestResponse(
        profile_id=profile.id,
        module_type=profile.module_type,
        auth_type=profile.auth_type,
        success=result.success,
        message=result.message,
        status_code=result.status_code,
        has_storage_state=bool(result.storage_state_path or profile.storage_state_path),
    )
