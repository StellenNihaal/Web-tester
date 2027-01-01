"""Runs new tests by themselves when the project's owner switched "Run new tests by themselves" on.

The most critical tests and the tests that change data run first: they find the bugs that hurt most.
Switching the setting on is the user's approval of those tests, data-changing ones included
(audit-logged as ``project.auto_run_new_tests``). Each chosen test is still approved and checked by the same
rules as a click on Execute, so a test that changes data never runs on a production project.
Medium and low tests (filters, tabs, layout) wait for a click.
"""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

from sqlalchemy.orm import Session

from app.automation.auth_manager import backend_profile_id
from app.config import settings
from app.models.execution import TestRun
from app.models.job import BackgroundJob
from app.models.project import Project
from app.models.test_case import TestCase
from app.security.access_control import record_audit_event
from app.security.execution_policy import enforce_test_execution_policy
from app.services.devices import size_of
from app.services.test_review import TestReviewService

logger = logging.getLogger(__name__)

# A run of more tests takes too long to wait for; the others stay ready for a click.
MAX_AUTO_RUN = 20

_PRIORITY = {"P0": 3, "P1": 2, "P2": 1, "P3": 0}
_SEVERITY = {"critical": 3, "high": 2, "medium": 1, "low": 0}


def _rank(tc: TestCase) -> tuple[int, int, int]:
    priority = str((tc.structured_definition or {}).get("priority") or "P2")
    return _SEVERITY.get(tc.severity, 1), int(bool(tc.is_destructive)), _PRIORITY.get(priority, 1)


def worth_running_now(tc: TestCase, *, production: bool) -> bool:
    """Critical or high, or it changes data. On production a test that changes data never runs."""
    if tc.is_destructive and production:
        return False
    return tc.is_destructive or tc.severity in ("critical", "high")


def choose_tests_to_run(cases: list[TestCase], *, production: bool = False) -> list[TestCase]:
    """The most critical tests first; at the same severity, the ones that change data first."""
    chosen = [tc for tc in cases if worth_running_now(tc, production=production)]
    chosen.sort(key=lambda tc: (tuple(-n for n in _rank(tc)), tc.id or 0))
    return chosen[:MAX_AUTO_RUN]


def start_auto_run(db: Session, project: Project, cases: list[TestCase], *, user_id: int, module_type: str) -> dict[str, Any] | None:
    """Approve and queue the chosen tests as one run. Returns what was started, or None when nothing was chosen."""
    from app.services.job_lifecycle import publish
    from app.workers.jobs_worker import run_backend_tests_job_task, run_frontend_tests_job_task

    production = project.environment_type == "production"
    chosen = choose_tests_to_run(cases, production=production)
    if not chosen:
        return None
    ids = [tc.id for tc in chosen]
    # The switch is the confirmation of the data-changing ones; production refuses them all the same.
    confirmed = any(tc.is_destructive for tc in chosen)
    TestReviewService(db, user_id).batch_approve(project.id, ids, confirm_destructive=confirmed)
    enforce_test_execution_policy(project, chosen, confirm_destructive=confirmed)

    frontend = module_type == "frontend"
    # In the browser the project's saved login is used where a test needs one.
    login_id = None if frontend else backend_profile_id(db, project.id)
    payload: dict[str, Any] = {"test_case_ids": ids, "auth_profile_id": login_id, "confirm_destructive": confirmed}
    width, height = size_of(project) if frontend else (None, None)
    if frontend:
        payload.update(browser="chromium", viewport_width=width, viewport_height=height)
    job_type = f"{module_type}_execution"
    raw = json.dumps({"t": job_type, "p": project.id, "d": payload, "auto": True}, sort_keys=True)
    run = TestRun(
        project_id=project.id,
        module_type=module_type,
        auth_profile_id=login_id,
        browser="chromium" if frontend else None,
        viewport_width=width,
        viewport_height=height,
        status="queued",
        total_tests=len(ids),
        created_by=user_id,
    )
    db.add(run)
    db.flush()
    job = BackgroundJob(
        project_id=project.id,
        user_id=user_id,
        job_type=job_type,
        status="queued",
        progress_percent=0,
        current_step="Queued by itself after the tests were written",
        idempotency_key=hashlib.sha256(raw.encode("utf-8")).hexdigest()[:64],
        request_payload={**payload, "started_by": "auto_run_new_tests"},
        result_reference={"run_id": run.id},
    )
    db.add(job)
    db.flush()
    record_audit_event(
        db, user_id=user_id, project_id=project.id, action="job.enqueued", entity_type="background_job", entity_id=job.id,
        metadata={"job_type": job_type, "started_by": "auto_run_new_tests"},
    )
    db.commit()
    db.refresh(job)
    task = run_frontend_tests_job_task if frontend else run_backend_tests_job_task
    publish(db, task, job.id, run.id, ids, confirmed, settings.ALLOW_LOCAL_TARGETS, job=job, run=run)
    changes_data = sum(1 for tc in chosen if tc.is_destructive)
    logger.info("Auto-run job %s started %s of %s new %s tests", job.id, len(ids), len(cases), module_type)
    return {"job_id": job.id, "run_id": run.id, "test_case_ids": ids, "test_count": len(ids), "waiting_for_click": len(cases) - len(ids), "changes_data": changes_data}
