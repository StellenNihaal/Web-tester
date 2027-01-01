from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.config import settings
from app.database.session import get_db
from app.models.user import User
from app.security.access_control import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    create_session_token,
    get_current_user,
    hash_password,
    record_audit_event,
    verify_password,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=8, max_length=128)
    full_name: Optional[str] = Field(default=None, max_length=150)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=1, max_length=128)


class ProfileUpdate(BaseModel):
    full_name: str = Field(..., max_length=150)

    @field_validator("full_name")
    @classmethod
    def _not_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Enter a name.")
        return value.strip()


class PasswordChange(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=8, max_length=128)


class UserSessionInfo(BaseModel):
    id: int
    email: str
    full_name: Optional[str] = None
    role: str
    is_active: bool

    model_config = {"from_attributes": True}


class AuthSessionResponse(BaseModel):
    user: UserSessionInfo


def _set_session_cookie(response: Response, user: User) -> None:
    token = create_session_token(user)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=(settings.APP_ENV == "production"),
        path="/",
    )


@router.post("/register", response_model=AuthSessionResponse, status_code=status.HTTP_201_CREATED)
def register_user(
    payload: RegisterRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> AuthSessionResponse:
    if not settings.SIGNUP_OPEN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="New accounts are switched off. Ask the person who runs this Web Tester for an account.",
        )
    email = payload.email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Enter a valid email address.",
        )

    existing = db.query(User).filter(User.email == email).first()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    user = User(
        email=email,
        hashed_password=hash_password(payload.password),
        full_name=(payload.full_name or email.split("@")[0]).strip(),
        role="tester",
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    record_audit_event(
        db,
        user_id=user.id,
        project_id=None,
        action="auth.registered",
        entity_type="user",
        entity_id=user.id,
    )
    db.commit()

    _set_session_cookie(response, user)
    return AuthSessionResponse(user=UserSessionInfo.model_validate(user))


@router.post("/login", response_model=AuthSessionResponse)
def login_user(
    payload: LoginRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> AuthSessionResponse:
    email = payload.email.strip().lower()
    user = db.query(User).filter(User.email == email).first()
    if user is None or not verify_password(payload.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive.",
        )

    record_audit_event(
        db,
        user_id=user.id,
        project_id=None,
        action="auth.login",
        entity_type="user",
        entity_id=user.id,
    )
    db.commit()

    _set_session_cookie(response, user)
    return AuthSessionResponse(user=UserSessionInfo.model_validate(user))


@router.post("/logout")
def logout_user(response: Response) -> dict[str, str]:
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"status": "logged_out"}


@router.get("/me", response_model=UserSessionInfo)
def get_me(current_user: User = Depends(get_current_user)) -> User:
    return current_user


@router.patch("/me", response_model=UserSessionInfo)
def update_me(
    payload: ProfileUpdate, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> User:
    current_user.full_name = payload.full_name
    record_audit_event(
        db, user_id=current_user.id, project_id=None, action="auth.profile_changed", entity_type="user", entity_id=current_user.id
    )
    db.commit()
    db.refresh(current_user)
    return current_user


@router.post("/password", response_model=AuthSessionResponse)
def change_password(
    payload: PasswordChange,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AuthSessionResponse:
    """Ends the sessions on other devices. This one goes on with a new cookie."""
    # 400, not 401: the session is fine, and the dashboard signs out at a 401.
    if not verify_password(payload.current_password, current_user.hashed_password):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The current password is not correct.")
    if payload.new_password == payload.current_password:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The new password is the same as the current one.")
    current_user.hashed_password = hash_password(payload.new_password)
    record_audit_event(
        db, user_id=current_user.id, project_id=None, action="auth.password_changed", entity_type="user", entity_id=current_user.id
    )
    db.commit()
    db.refresh(current_user)
    _set_session_cookie(response, current_user)
    return AuthSessionResponse(user=UserSessionInfo.model_validate(current_user))
