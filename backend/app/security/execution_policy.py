import threading
import time
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.engine import Connection, Engine, Row
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.project import Project
from app.models.test_case import TestCase
from app.security.target_validation import (
    TargetValidationError,
    extract_hostname,
    is_domain_allowed,
    normalize_allowed_domain,
)


class ExecutionPolicyError(PermissionError):
    """Raised when a test case or run violates execution safety policies.

    `code` is a stable machine-readable reason; the message is human-readable.
    """

    def __init__(
        self,
        message: str,
        *,
        code: str = "EXECUTION_POLICY_VIOLATION",
        project_id: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.project_id = project_id


@dataclass(frozen=True)
class ExecutionLimits:
    browser_launch_timeout_ms: int = 30000
    step_timeout_ms: int = 15000
    navigation_timeout_ms: int = 45000
    element_timeout_ms: int = 15000
    action_timeout_ms: int = 15000
    assertion_timeout_ms: int = 15000
    max_navigation_retries: int = 1
    max_transient_step_retries: int = 1
    test_timeout_s: int = 180
    crawl_page_timeout_ms: int = 60000
    run_timeout_s: int = 600
    max_requests_per_second: float = 5.0


class DomainRateLimiter:
    """Thread-safe per-domain interval rate limiter."""

    def __init__(self, max_rps: float = 5.0) -> None:
        self.min_interval = 1.0 / max_rps if max_rps > 0 else 0.0
        self._lock = threading.Lock()
        self._last_ts_by_domain: dict[str, float] = {}

    def wait(self, domain: str | None = None) -> None:
        if self.min_interval <= 0:
            return
        key = (domain or "__global__").lower().strip() or "__global__"
        sleep_for = 0.0
        with self._lock:
            now = time.monotonic()
            last_ts = self._last_ts_by_domain.get(key, 0.0)
            target_ts = max(now, last_ts + self.min_interval)
            sleep_for = max(0.0, target_ts - now)
            self._last_ts_by_domain[key] = target_ts
        if sleep_for > 0:
            time.sleep(sleep_for)


def enforce_test_execution_policy(
    project: Project,
    test_cases: list[TestCase],
    *,
    confirm_destructive: bool = False,
) -> None:
    """Ensure all test cases are approved and safe for the project's environment."""
    if not test_cases:
        raise ExecutionPolicyError("No test cases provided for execution.")

    for tc in test_cases:
        if tc.project_id != project.id:
            raise ExecutionPolicyError(f"Test case {tc.id} does not belong to project {project.id}.")
        if tc.approval_status != "approved" or tc.approved_at is None:
            raise ExecutionPolicyError(
                f"Refusing to execute unapproved test case {tc.id} (status={tc.approval_status})."
            )
        if tc.is_destructive:
            if project.environment_type == "production":
                raise ExecutionPolicyError(
                    f"Destructive test case {tc.id} cannot be executed against production."
                )
            if not confirm_destructive:
                raise ExecutionPolicyError(
                    f"Destructive test case {tc.id} requires confirm_destructive=true."
                )


def _load_persisted_target(db: Session | Any | None, project_id: int) -> Row[Any] | None:
    """Read the committed verification state of a project, bypassing all ORM-cached data.

    Selecting columns on a separate connection avoids both the session identity map and the
    caller's REPEATABLE READ snapshot, and never overwrites pending changes on loaded objects
    (which `refresh()`/`populate_existing()` would do).
    """
    unavailable = ExecutionPolicyError(
        "A live SQLAlchemy database session is required to confirm target_verified=True "
        f"for project {project_id}.",
        code="VERIFICATION_DB_UNAVAILABLE",
        project_id=project_id,
    )
    if not isinstance(db, Session):
        raise unavailable

    stmt = select(Project.id, Project.target_verified, Project.allowed_domains).where(
        Project.id == project_id
    )
    try:
        bind = db.get_bind(mapper=Project)
        if isinstance(bind, Engine):
            with bind.connect() as conn:
                return conn.execute(stmt).one_or_none()
        if isinstance(bind, Connection):
            # The caller pinned the session to one connection, so its transaction is the only view.
            return bind.execute(stmt).one_or_none()
    except SQLAlchemyError as exc:
        raise unavailable from exc
    raise unavailable


def _usable_allowed_domains(entries: Any) -> list[str]:
    """Return persisted domains in canonical form, ignoring malformed or overly broad entries."""
    usable: list[str] = []
    for entry in entries if isinstance(entries, list) else []:
        try:
            # Ownership check only; validate_target_url() decides whether local targets are allowed.
            usable.append(normalize_allowed_domain(entry, allow_local=True))
        except TargetValidationError:
            continue
    return usable


def enforce_verified_target(
    project: Project | Any | None,
    *,
    target_url: str | None = None,
    require_verified_target: bool = False,
    db: Session | Any | None = None,
    expected_project_id: int | None = None,
) -> None:
    """Enforce authoritative server-side target verification and project domain ownership.

    Fails closed: when verification is required, only the committed Project row proves it.
    `project` merely identifies the row; its attributes are never trusted as verification.
    SSRF validation remains separate via `validate_target_url()`.
    """
    if not require_verified_target:
        return

    supplied_id = getattr(project, "id", None)
    pid = expected_project_id if expected_project_id is not None else supplied_id
    if not isinstance(pid, int) or isinstance(pid, bool):
        raise ExecutionPolicyError(
            "Authoritative project record not found for target verification.",
            code="VERIFICATION_PROJECT_NOT_FOUND",
        )
    if supplied_id is not None and supplied_id != pid:
        raise ExecutionPolicyError(
            f"Target verification project mismatch: expected {pid}, got {supplied_id}.",
            code="VERIFICATION_PROJECT_MISMATCH",
            project_id=pid,
        )

    persisted = _load_persisted_target(db, pid)
    if persisted is None or persisted.id != pid:
        raise ExecutionPolicyError(
            "Authoritative project record not found for target verification.",
            code="VERIFICATION_PROJECT_NOT_FOUND",
            project_id=pid,
        )

    if persisted.target_verified is not True:
        raise ExecutionPolicyError(
            f"Project {pid} target is not verified "
            "(target_verified=True is required before execution).",
            code="TARGET_NOT_VERIFIED",
            project_id=pid,
        )

    try:
        host = extract_hostname(target_url or "")
    except TargetValidationError as exc:
        raise ExecutionPolicyError(
            f"A valid target URL is required to verify project {pid}.",
            code="TARGET_URL_INVALID",
            project_id=pid,
        ) from exc
    if not is_domain_allowed(host, _usable_allowed_domains(persisted.allowed_domains)):
        raise ExecutionPolicyError(
            f"Target host '{host}' is not within verified project {pid} allowed domains.",
            code="TARGET_OUTSIDE_ALLOWED_DOMAINS",
            project_id=pid,
        )
