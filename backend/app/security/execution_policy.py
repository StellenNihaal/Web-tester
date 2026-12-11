import threading
import time
from dataclasses import dataclass

from app.models.project import Project
from app.models.test_case import TestCase


class ExecutionPolicyError(PermissionError):
    """Raised when a test case or run violates execution safety policies."""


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
