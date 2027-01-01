import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any

from fastapi import Cookie, Depends, HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, object_session
from sqlalchemy.orm.exc import UnmappedInstanceError

from app.config import settings
from app.database.session import get_db
from app.models.project import Project
from app.models.project_extras import ProjectMember
from app.models.reporting import AuditLog
from app.models.user import User

SESSION_COOKIE_NAME = "wt_session"
SESSION_TTL_SECONDS = 86400  # 24 hours
_PBKDF2_ITERATIONS = 100_000
# Without a SECRET_KEY, sessions end when the API restarts. A fixed default could be used to forge them.
_RANDOM_SECRET = secrets.token_hex(32)


def _session_secret() -> bytes:
    key = settings.SECRET_KEY.strip() or _RANDOM_SECRET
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


def _password_mark(user: User) -> str:
    """Changes with the password, so that a new password ends every older session. Says nothing about the password."""
    return hmac.new(_session_secret(), user.hashed_password.encode("utf-8"), hashlib.sha256).hexdigest()[:16]


def create_session_token(user: User, ttl_seconds: int = SESSION_TTL_SECONDS) -> str:
    """Create an HMAC-SHA256 signed session cookie token."""
    payload = {
        "uid": user.id,
        "email": user.email,
        "pw": _password_mark(user),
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
    db: Session = Depends(get_db),
) -> User:
    """The user who signed in with a password. Only the signed session cookie proves that."""
    if not wt_session:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Please sign in.")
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
    # Sessions from before this check have no mark. They end by themselves within a day.
    if "pw" in claims and not hmac.compare_digest(str(claims["pw"]), _password_mark(user)):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="The password was changed. Please sign in again.",
        )
    return user


def may_use_project(project: Project, user_id: int) -> bool:
    """The owner, or a user the owner shares the project with."""
    if project.owner_id == user_id:
        return True
    try:
        db = object_session(project)
    except UnmappedInstanceError:
        return False
    if db is None:
        return False
    found = db.query(ProjectMember.id).filter(ProjectMember.project_id == project.id, ProjectMember.user_id == user_id)
    return found.first() is not None


def usable_projects(user: User) -> Any:
    """The same rule as verify_project_access, as a filter for lists of projects."""
    if user.role == "admin":
        return Project.id.is_not(None)
    shared = select(ProjectMember.project_id).where(ProjectMember.user_id == user.id)
    return or_(Project.owner_id == user.id, Project.id.in_(shared))


def verify_project_owner(project: Project, current_user: User) -> Project:
    """For what members may not do: delete the project, or decide who else can use it."""
    if current_user.role != "admin" and project.owner_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the owner of the project can do this.")
    return project


def verify_project_access(project: Project, current_user: User) -> Project:
    """Enforce project-level access: admins, the owner, and members the owner added."""
    if current_user.role == "admin":
        return project
    if not may_use_project(project, current_user.id):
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
