"""Runs that a CI workflow starts with a key: the approved tests of one project that leave data unchanged."""
import hashlib
import secrets

from sqlalchemy.orm import Session

from app.database.base import utc_now
from app.models.execution import TestResult, TestRun
from app.models.project import Project
from app.models.project_extras import CiKey
from app.models.test_case import TestCase
from app.models.user import User
from app.schemas.ci import CiFailure, CiRunResult
from app.security.access_control import may_use_project
from app.services.chat_reports import failure_text, title_of

_START = "wt_"
MAX_KEYS = 10  # of one project


def _hash(key: str) -> str:
    # The key is 256 random bits, so a fast hash is enough: there is nothing to guess.
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def new_key(db: Session, project: Project, user: User, name: str) -> tuple[CiKey, str]:
    """The saved row, and the key itself, which is never stored."""
    key = _START + secrets.token_urlsafe(32)
    row = CiKey(project_id=project.id, created_by=user.id, name=name, key_hash=_hash(key), hint=key[-4:])
    db.add(row)
    db.flush()
    return row, key


def find_key(db: Session, key: str) -> tuple[CiKey, Project, User] | None:
    """None for an unknown key, and when the user who made it may no longer use the project."""
    if not key.startswith(_START):
        return None
    row = db.query(CiKey).filter(CiKey.key_hash == _hash(key)).first()
    if row is None:
        return None
    project, user = db.get(Project, row.project_id), db.get(User, row.created_by)
    if project is None or user is None or not user.is_active or not (user.role == "admin" or may_use_project(project, user.id)):
        return None
    row.last_used_at = utc_now()
    db.commit()
    return row, project, user


def _cell(text: str) -> str:
    return text.replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ").replace("<", "&lt;")


def result_of(db: Session, runs: list[TestRun]) -> CiRunResult:
    rows = (
        db.query(TestResult, TestCase)
        .outerjoin(TestCase, TestCase.id == TestResult.test_case_id)
        .filter(TestResult.test_run_id.in_([r.id for r in runs]))
        .order_by(TestResult.id)
        .all()
    )
    count = {s: sum(1 for r, _ in rows if r.status == s) for s in ("passed", "failed", "error")}
    total = sum(r.total_tests for r in runs)
    if any(r.status in ("queued", "running") for r in runs):
        status = "running"
    else:
        # A run that was stopped, or a test without a result, is no success.
        status = "passed" if count["passed"] == total and all(r.status == "completed" for r in runs) else "failed"
    failures = [
        CiFailure(title=title_of(case), status="failed" if result.status == "failed" else "blocked", reason=failure_text(result, case, 300))
        for result, case in rows
        if result.status in ("failed", "error")
    ]
    lines = [f"### WebTester: {count['passed']} of {total} tests passed", ""]
    if failures:
        lines += ["| Test | Result | Why |", "| --- | --- | --- |"]
        lines += [f"| {_cell(f.title)} | {f.status} | {_cell(f.reason)} |" for f in failures]
    if status == "failed" and not failures:
        lines.append("The run ended before every test was done.")
    return CiRunResult(
        status=status, total=total, passed=count["passed"], failed=count["failed"], blocked=count["error"], failures=failures, summary="\n".join(lines)
    )


def comment_text(result: CiRunResult, project: Project, run_ids: list[int], page: str | None) -> str:
    """What the workflow writes under a pull request, as Markdown. `page` is the address of this app."""
    done = result.passed + result.failed + result.blocked
    if result.status == "running":
        head = f"WebTester is running: {done} of {result.total} tests done"
    elif result.status == "passed":
        head = "WebTester: everything passed"
    elif result.failed:
        head = f"WebTester: {result.failed} failed"
    else:
        head = f"WebTester ran into trouble: {result.blocked} blocked" if result.blocked else "WebTester: the run ended early"
    links = [f"[View Full Report]({page.rstrip('/')}/?project={project.id}&tab=runs&run={i})" for i in run_ids] if page else []
    counts = f"**Results:** {result.passed} passed · {result.failed} failed · {result.blocked} blocked · {result.total} total"
    lines = [f"### {head}", "", " · ".join([counts, *links])]
    if result.failures:
        lines += ["", f"<details><summary>{len(result.failures)} to look at</summary>", "", "| Test | Result | Why |", "| --- | --- | --- |"]
        lines += [f"| {_cell(x.title)} | {x.status} | {_cell(x.reason)} |" for x in result.failures[:50]]
        lines += ["", "</details>"]
    return "\n".join(lines)
