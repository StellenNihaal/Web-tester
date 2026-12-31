"""Turns the audit log of a project into sentences."""
from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.models.reporting import AuditLog
from app.models.user import User
from app.schemas.project_home import ActivityItem
from app.security.redaction import redact_sensitive_data

_JOBS = {
    "website_crawl": "started exploring the website",
    "frontend_test_generation": "had website tests written",
    "backend_test_generation": "had API tests written",
    "frontend_execution": "started website tests",
    "backend_execution": "started API tests",
    "code_analysis": "had the code read",
    "seo_check": "started an SEO check",
}
_TEXTS = {
    "project.created": "created the project",
    "auth_profile.auto_signup": "had an account created on the website",
    "bug_report.status_updated": "changed the status of a bug",
    "code_analysis.deleted": "deleted a code analysis",
    "execution_report.generated": "opened a report for the first time",
    "job.cancelled": "stopped a step",
    "test_case.approved": "approved a test",
    "test_case.batch_approved": "approved a test",
    "test_case.rejected": "rejected a test",
    "test_case.updated": "changed a test",
    "test_case.destructive_set": "changed whether a test may change data",
    "ci_key.created": "made a key for GitHub",
    "ci_key.deleted": "deleted a key for GitHub",
    "ci_key.run_started": "had tests started by GitHub",
    "schedule.created": "created a schedule",
    "schedule.changed": "changed a schedule",
    "schedule.deleted": "deleted a schedule",
    "project.extra_instructions": "changed the extra instructions",
    "brief.written": "had the brief written",
}


def describe(entry: AuditLog, count: int = 1) -> str:
    """What was done, without the name in front. An unknown action stays readable."""
    more: dict[str, Any] = entry.metadata_json if isinstance(entry.metadata_json, dict) else {}
    if entry.action == "job.enqueued":
        return _JOBS.get(str(more.get("job_type")), "started a step")
    if entry.action == "auth_profile.manual_login":
        return "logged in by hand" if more.get("success") else "tried to log in by hand"
    if entry.action == "project.auto_run_new_tests":
        return "switched automatic runs of new tests " + ("on" if more.get("enabled") else "off")
    if entry.action == "project.ai_model":
        return f"switched the AI model to {more.get('label') or 'Automatic'}"
    if entry.action.startswith("test_case.") and entry.action in _TEXTS:
        return _TEXTS[entry.action] if count == 1 else _TEXTS[entry.action].replace("a test", f"{count} tests")
    name = str(more.get("name") or "")[:200]
    for action, verb in (
        ("document.added", "added the document"), ("document.deleted", "deleted the document"),
        ("test_file.added", "added the test file"), ("test_file.deleted", "deleted the test file"),
        ("test_file.described", "described the test file"),
        ("environment.added", "added the environment"), ("environment.changed", "changed the environment"),
        ("environment.default", "made this the default environment:"), ("environment.deleted", "deleted the environment"),
        ("code.downloaded", "downloaded the code of"), ("member.added", "shared the project with"),
        ("member.removed", "stopped sharing with"),
    ):
        if entry.action == action:
            return f"{verb} {name}".strip()
    return _TEXTS.get(entry.action) or entry.action.replace("_", " ").replace(".", ": ")


TOGETHER = timedelta(minutes=2)


def activity_items(db: Session, project_id: int, *, before_id: int | None, limit: int) -> list[ActivityItem]:
    query = db.query(AuditLog).filter(AuditLog.project_id == project_id)
    if before_id is not None:
        query = query.filter(AuditLog.id < before_id)
    groups: list[list[AuditLog]] = []
    for entry in query.order_by(AuditLog.id.desc()).limit(limit * 20):
        last = groups[-1][-1] if groups else None
        if (
            last is not None and entry.action.startswith("test_case.") and entry.action == last.action and entry.user_id == last.user_id
            and last.created_at - entry.created_at < TOGETHER
        ):
            groups[-1].append(entry)
        elif len(groups) == limit:
            break
        else:
            groups.append([entry])
    people = {
        u.id: u.full_name or u.email for u in db.query(User).filter(User.id.in_({g[0].user_id for g in groups if g[0].user_id} or {0}))
    }
    return [
        ActivityItem(
            id=group[-1].id,  # the oldest one: what comes next is before it
            text=str(redact_sensitive_data(describe(group[0], len(group)))),
            who=people.get(group[0].user_id, "WebTester"),
            action=group[0].action,
            entity_type=group[0].entity_type,
            entity_id=group[0].entity_id if len(group) == 1 else None,
            created_at=group[0].created_at,
        )
        for group in groups
    ]
