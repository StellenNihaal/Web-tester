"""The numbers and states that the project page and the sidebar show."""
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session, defer, joinedload

from app.models.auth_profile import AuthProfile
from app.models.chat import ChatSession, TestSchedule
from app.models.code_analysis import CodeAnalysis
from app.models.discovery import DiscoveredEndpoint, DiscoveredPage
from app.models.execution import TestResult, TestRun
from app.models.job import BackgroundJob
from app.models.project import Project
from app.models.project_extras import CiKey, ProjectDocument, ProjectEnvironment
from app.models.seo import SeoReport
from app.models.test_case import TestCase
from app.models.user import User
from app.schemas.project_home import DocumentResponse, FileResponseItem, LastResults, LatestCounts, LatestResult, LoginState, Output, ProjectListFacts, ProjectOverview
from app.services.failure_triage import by_rules, stopped_at_login
from app.services.project_context import brief_of
from app.services.test_files import list_test_files

MAX_OUTPUTS = 20
_LOGIN_FAILED = ("login_failed", "verification_required")


def document_response(document: ProjectDocument) -> DocumentResponse:
    return DocumentResponse(
        id=document.id, kind=document.kind, name=document.name, chars=len(document.text), cut=document.is_cut, created_at=document.created_at
    )


def _count(db: Session, model: Any, *conditions: Any) -> int:
    return db.query(func.count(model.id)).filter(*conditions).scalar() or 0


def _login_state(profile: AuthProfile | None, crawl: BackgroundJob | None) -> LoginState | None:
    """From the last exploration, unless the login was saved again after it."""
    if profile is None:
        return None
    seen = ((crawl.result_reference or {}).get("authentication") or {}) if crawl else {}
    # An exploration without a login, or with another one, says nothing about this one.
    if seen.get("auth_profile_id") not in (None, profile.id):
        seen = {}
    newer = crawl is None or crawl.completed_at is None or profile.updated_at > crawl.completed_at
    base = {"profile_id": profile.id, "name": profile.name}
    if seen.get("status") in _LOGIN_FAILED and not newer:
        return LoginState(**base, state="failed", message=str(seen.get("message") or "")[:300] or None, checked_at=crawl.completed_at)
    if profile.storage_state_path:
        return LoginState(**base, state="ok", checked_at=profile.updated_at if newer else crawl.completed_at)
    if seen.get("status") in ("signed_in", "signed_up") and not newer:
        return LoginState(**base, state="ok", checked_at=crawl.completed_at)
    return LoginState(**base, state="unknown")


def _last_results(db: Session, project_id: int) -> LastResults | None:
    """The newest finished run of the website tests and of the API tests, together."""
    runs = [
        run
        for module in ("frontend", "backend")
        if (
            run := db.query(TestRun)
            .filter(TestRun.project_id == project_id, TestRun.module_type == module, TestRun.status == "completed")
            .order_by(TestRun.id.desc())
            .first()
        )
    ]
    if not runs:
        return None
    return LastResults(
        run_ids=[r.id for r in runs],
        passed=sum(r.passed_tests for r in runs),
        failed=sum(r.failed_tests for r in runs),
        blocked=sum(r.error_tests for r in runs),
        finished_at=max((r.finished_at or r.created_at for r in runs)),
    )


def _newest_results(project_id: int, db: Session) -> Any:
    return (
        db.query(func.max(TestResult.id))
        .join(TestRun, TestRun.id == TestResult.test_run_id)
        .filter(TestRun.project_id == project_id)
        .group_by(TestResult.test_case_id)
    ).scalar_subquery()


def _latest_counts(db: Session, project_id: int) -> LatestCounts:
    rows = (
        db.query(TestResult.status, func.count(TestResult.id))
        .join(TestCase, TestCase.id == TestResult.test_case_id)
        .filter(TestResult.id.in_(_newest_results(project_id, db)), TestCase.approval_status != "rejected")
        .group_by(TestResult.status)
    )
    counts = {status: count for status, count in rows}
    return LatestCounts(passed=counts.get("passed", 0), failed=counts.get("failed", 0), blocked=counts.get("error", 0))


def list_facts(db: Session, projects: list[Project], user: User) -> list[ProjectListFacts]:
    """For the list of all projects. The number of queries does not grow with the number of projects."""
    ids = [p.id for p in projects]
    if not ids:
        return []
    newest = (
        db.query(func.max(TestResult.id).label("id"))
        .join(TestRun, TestRun.id == TestResult.test_run_id)
        .filter(TestRun.project_id.in_(ids))
        .group_by(TestResult.test_case_id)
    ).subquery()
    counts: dict[int, dict[str, int]] = {}
    for project_id, status, count in (
        db.query(TestCase.project_id, TestResult.status, func.count(TestResult.id))
        .join(newest, newest.c.id == TestResult.id)
        .join(TestCase, TestCase.id == TestResult.test_case_id)
        .filter(TestCase.approval_status != "rejected")
        .group_by(TestCase.project_id, TestResult.status)
    ):
        counts.setdefault(project_id, {})[status] = count

    active = {p.id: p.updated_at for p in projects}
    for model, moment in (
        (TestRun, func.coalesce(TestRun.finished_at, TestRun.created_at)),
        (BackgroundJob, BackgroundJob.updated_at),
        (ChatSession, ChatSession.updated_at),
    ):
        for project_id, last in db.query(model.project_id, func.max(moment)).filter(model.project_id.in_(ids)).group_by(model.project_id):
            active[project_id] = max(active[project_id], last)

    def having(model: Any, *conditions: Any) -> set[int]:
        return {i for (i,) in db.query(model.project_id).filter(model.project_id.in_(ids), *conditions).distinct()}

    with_key, with_api_tests = having(CiKey), having(TestCase, TestCase.module_type == "backend")
    owners = {u.id: u for u in db.query(User).filter(User.id.in_({p.owner_id for p in projects}))}
    return [
        ProjectListFacts(
            project_id=p.id,
            latest=LatestCounts(passed=found.get("passed", 0), failed=found.get("failed", 0), blocked=found.get("error", 0)),
            last_activity=active[p.id],
            has_api=bool(p.api_base_url or p.swagger_url or p.id in with_api_tests),
            github_action=p.id in with_key,
            creator=(owners[p.owner_id].full_name or "").strip() or owners[p.owner_id].email.split("@")[0],
            is_shared=p.owner_id != user.id,
            may_delete=p.owner_id == user.id or user.role == "admin",
        )
        for p in projects
        for found in [counts.get(p.id, {})]
    ]


def latest_results(db: Session, project_id: int) -> list[LatestResult]:
    """The newest result of every test of the project that has ever run, and why it did not pass."""
    newest = _newest_results(project_id, db)
    # Only what is shown: the saved answers of the website are large.
    rows = db.query(TestResult.id, TestResult.test_case_id, TestResult.test_run_id, TestResult.status, TestResult.executed_at).filter(
        TestResult.id.in_(newest)
    ).all()
    wrong = [r.id for r in rows if r.status in ("failed", "error")]
    details = {
        r.id: r for r in db.query(TestResult).options(joinedload(TestResult.bug_report)).filter(TestResult.id.in_(wrong))
    } if wrong else {}
    cases = {c.id: c for c in db.query(TestCase).filter(TestCase.id.in_({r.test_case_id for r in details.values()}))} if wrong else {}
    before: dict[int, set[str]] = {}
    for case_id, status in (
        db.query(TestResult.test_case_id, TestResult.status)
        .join(TestRun, TestRun.id == TestResult.test_run_id)
        .filter(TestRun.project_id == project_id, TestResult.id.notin_(newest))
        .distinct()
    ):
        before.setdefault(case_id, set()).add(status)

    found = []
    for row in rows:
        result, earlier = details.get(row.id), before.get(row.test_case_id, set())
        change = None
        if row.status == "failed" and "passed" in earlier:
            change = "broke"
        elif row.status == "passed" and earlier & {"failed", "error"}:
            change = "recovered"
        found.append(LatestResult(
            test_case_id=row.test_case_id, run_id=row.test_run_id, status=row.status, executed_at=row.executed_at, result_id=row.id,
            cause=by_rules(result, cases.get(row.test_case_id))[1] if result is not None else None,
            at_login=result is not None and stopped_at_login(result), change=change,
        ))
    return found


def _outputs(db: Session, project_id: int) -> list[Output]:
    found: list[Output] = []
    brief = brief_of(db, project_id)
    if brief is not None:
        found.append(Output(kind="brief", id=brief.id, title="Brief of the website", created_at=brief.created_at))
    for run in (
        db.query(TestRun).filter(TestRun.project_id == project_id, TestRun.status == "completed").order_by(TestRun.id.desc()).limit(MAX_OUTPUTS)
    ):
        kind = "API test report" if run.module_type == "backend" else "Test report"
        found.append(Output(
            kind="report", id=run.id, title=f"{kind}: {run.passed_tests} of {run.total_tests} passed", module=run.module_type,
            created_at=run.finished_at or run.created_at,
        ))
    for code in (
        db.query(CodeAnalysis).options(defer(CodeAnalysis.results)).filter(CodeAnalysis.project_id == project_id)
        .order_by(CodeAnalysis.id.desc()).limit(5)
    ):
        serious = code.critical_count + code.high_count
        found.append(Output(
            kind="code", id=code.id, title=f"Code analysis of {code.source_name}: {serious} serious finding{'' if serious == 1 else 's'}",
            created_at=code.created_at,
        ))
    for seo in (
        db.query(SeoReport).options(defer(SeoReport.results)).filter(SeoReport.project_id == project_id).order_by(SeoReport.id.desc()).limit(5)
    ):
        found.append(Output(kind="seo", id=seo.id, title=f"SEO report: score {seo.score}", created_at=seo.created_at))
    return sorted(found, key=lambda o: o.created_at, reverse=True)[:MAX_OUTPUTS]


def _newest_crawl(db: Session, project_id: int) -> BackgroundJob | None:
    return (
        db.query(BackgroundJob)
        .filter(BackgroundJob.project_id == project_id, BackgroundJob.job_type == "website_crawl", BackgroundJob.status == "completed")
        .order_by(BackgroundJob.id.desc())
        .first()
    )


def login_state(db: Session, project_id: int, crawl: BackgroundJob | None = None) -> LoginState | None:
    """The saved login of the website, and whether it works as far as is known."""
    profile = (
        db.query(AuthProfile)
        .filter(AuthProfile.project_id == project_id, AuthProfile.module_type == "frontend", AuthProfile.is_active.is_(True))
        .order_by(AuthProfile.id.desc())
        .first()
    )
    return _login_state(profile, crawl or _newest_crawl(db, project_id))


def overview(db: Session, project: Project, user: User) -> ProjectOverview:
    pid = project.id
    crawl = _newest_crawl(db, pid)
    code = (
        db.query(CodeAnalysis.source_name).filter(CodeAnalysis.project_id == pid).order_by(CodeAnalysis.id.desc()).limit(1).scalar()
    )
    documents = db.query(ProjectDocument).filter(ProjectDocument.project_id == pid).order_by(ProjectDocument.id).all()
    wanted = TestCase.approval_status != "rejected"
    keys = [used for (used,) in db.query(CiKey.last_used_at).filter(CiKey.project_id == pid)]
    return ProjectOverview(
        project_id=pid,
        may_share=user.role == "admin" or project.owner_id == user.id,
        # The same page is saved again by every exploration.
        pages=db.query(func.count(func.distinct(DiscoveredPage.route_path))).filter(DiscoveredPage.project_id == pid).scalar() or 0,
        endpoints=_count(db, DiscoveredEndpoint, DiscoveredEndpoint.project_id == pid),
        tests=_count(db, TestCase, TestCase.project_id == pid, wanted),
        approved_tests=_count(db, TestCase, TestCase.project_id == pid, TestCase.approval_status == "approved"),
        runs=_count(db, TestRun, TestRun.project_id == pid),
        schedules=_count(db, TestSchedule, TestSchedule.project_id == pid),
        last_results=_last_results(db, pid),
        latest=_latest_counts(db, pid),
        login=login_state(db, pid, crawl),
        crawl_job_id=crawl.id if crawl else None,
        code_source=code,
        environments=1 + _count(db, ProjectEnvironment, ProjectEnvironment.project_id == pid),
        github="none" if not keys else "connected" if any(keys) else "key",
        documents=[document_response(d) for d in documents],
        test_files=[FileResponseItem(name=f.name, size_bytes=f.stat().st_size, note=(project.test_file_notes or {}).get(f.name)) for f in list_test_files(pid)],
        outputs=_outputs(db, pid),
    )
