import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any

from fastapi import Cookie, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from app.config import settings
from app.database.session import get_db
from app.models.project import Project
from app.models.reporting import AuditLog
from app.models.user import User

SESSION_COOKIE_NAME = "wt_session"
SESSION_TTL_SECONDS = 86400  # 24 hours
_PBKDF2_ITERATIONS = 100_000


def _session_secret() -> bytes:
    key = settings.SECRET_KEY.strip() or "dev-only-session-secret"
    return key.encode("utf-8")


def hash_password(password: str) -> str:
    """Hash a password using salted PBKDF2-SHA256."""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS
    )
    salt_b64 = base64.urlsafe_b64encode(salt).decode("ascii")
    hash_b64 = base64.urlsafe_b64encode(digest).decode("ascii")
    return f"pbkdf2_sha256${salt_b64}${hash_b64}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password against a stored PBKDF2-SHA256 hash."""
    if not stored_hash or not stored_hash.startswith("pbkdf2_sha256$"):
        return False
    parts = stored_hash.split("$")
    if len(parts) != 3:
        return False
    try:
        salt = base64.urlsafe_b64decode(parts[1].encode("ascii"))
        expected = base64.urlsafe_b64decode(parts[2].encode("ascii"))
    except Exception:
        return False
    computed = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS
    )
    return hmac.compare_digest(computed, expected)


def create_session_token(user: User, ttl_seconds: int = SESSION_TTL_SECONDS) -> str:
    """Create an HMAC-SHA256 signed session cookie token."""
    payload = {
        "uid": user.id,
        "email": user.email,
        "exp": int(time.time()) + ttl_seconds,
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    body = base64.urlsafe_b64encode(raw).decode("ascii")
    sig = hmac.new(_session_secret(), body.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def verify_session_token(token: str) -> dict[str, Any] | None:
    """Validate signature and expiration of a signed session cookie token."""
    if not token or "." not in token:
        return None
    body, sig = token.rsplit(".", 1)
    expected_sig = hmac.new(
        _session_secret(), body.encode("ascii"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(body.encode("ascii")).decode("utf-8"))
    except Exception:
        return None
    if int(payload.get("exp", 0)) < int(time.time()):
        return None
    return payload


def get_current_user(
    wt_session: str | None = Cookie(default=None, alias=SESSION_COOKIE_NAME),
    x_user_email: str | None = Header(default=None, alias="X-User-Email"),
    db: Session = Depends(get_db),
) -> User:
    """
    Resolve the authenticated user via signed HttpOnly session cookie,
    explicit X-User-Email header, or local dev fallback.
    """
    if wt_session:
        claims = verify_session_token(wt_session)
        if claims is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Session expired or invalid. Please sign in again.",
            )
        user = db.query(User).filter(User.id == claims.get("uid")).first()
        if user is None or not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User session is no longer active.",
            )
        return user

    if x_user_email:
        email = x_user_email.strip().lower()
        user = db.query(User).filter(User.email == email).first()
        if user is None:
            user = User(
                email=email,
                hashed_password="!external-header-user",
                full_name=email.split("@")[0],
                role="tester",
                is_active=True,
            )
            db.add(user)
            db.commit()
            db.refresh(user)
        if not user.is_active:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Inactive user account")
        return user

    if settings.APP_ENV == "production":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication header X-User-Email is required in production.",
        )

    admin = db.query(User).filter(User.email == "admin@webtester.local").first()
    if admin is None:
        admin = User(
            email="admin@webtester.local",
            hashed_password="!local-dev-placeholder-not-for-login",
            full_name="Workspace Admin",
            role="admin",
            is_active=True,
        )
        db.add(admin)
        db.commit()
        db.refresh(admin)
    return admin


def verify_project_access(project: Project, current_user: User) -> Project:
    """Enforce project-level ownership/admin access control."""
    if current_user.role == "admin":
        return project
    if project.owner_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to access this project.",
        )
    return project


def record_audit_event(
    db: Session,
    *,
    user_id: int | None,
    project_id: int | None,
    action: str,
    entity_type: str,
    entity_id: int | None = None,
    metadata: dict | None = None,
) -> None:
    db.add(
        AuditLog(
            user_id=user_id,
            project_id=project_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            metadata_json=metadata,
        )
    )
