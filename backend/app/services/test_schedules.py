"""Starts the approved tests of a project at fixed times. Tests that change data, or were not approved, never start here."""
import logging
import threading
from calendar import monthrange
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.automation.auth_manager import backend_profile_id
from app.database.base import utc_now
from app.database.session import SessionLocal
from app.models.chat import TestSchedule
from app.models.test_case import TestCase
from app.models.user import User

logger = logging.getLogger(__name__)

MAX_TESTS = 100  # in one scheduled run of a module


def next_time(schedule: TestSchedule, after: datetime) -> datetime:
    """The next moment after `after` (both UTC without zone), at the local time of the schedule's zone."""
    zone = ZoneInfo(schedule.timezone)
    now = after.replace(tzinfo=timezone.utc).astimezone(zone)
    at = now.replace(minute=schedule.minute, second=0, microsecond=0)
    if schedule.frequency == "hourly":
        while at <= now:
            at += timedelta(hours=1)
    else:
        at = at.replace(hour=schedule.hour)
        if schedule.frequency == "weekly":
            at += timedelta(days=(schedule.weekday - at.weekday()) % 7)
        elif schedule.frequency == "monthly":
            at = at.replace(day=schedule.day)
        while at <= now:
            step = {"daily": 1, "weekly": 7}.get(schedule.frequency) or monthrange(at.year, at.month)[1]
            at += timedelta(days=step)
    return at.astimezone(timezone.utc).replace(tzinfo=None)


def start_approved_tests(db: Session, project_id: int, user: User) -> Iterator[int]:
    """Queue every approved test that leaves data unchanged, a run for each module. Yields the id of each run that was started."""
    from app.api.jobs import enqueue_backend_execution_job, enqueue_frontend_execution_job
    from app.schemas.execution import BackendRunCreate, FrontendRunCreate

    for module, enqueue, payload in (
        ("frontend", enqueue_frontend_execution_job, FrontendRunCreate),
        ("backend", enqueue_backend_execution_job, BackendRunCreate),
    ):
        ids = [i for (i,) in (
            db.query(TestCase.id)
            .filter(
                TestCase.project_id == project_id, TestCase.module_type == module,
                TestCase.approval_status == "approved", TestCase.is_destructive.is_(False),
            )
            .order_by(TestCase.id.asc())
            .limit(MAX_TESTS)
        )]
        if ids:
            login = {"auth_profile_id": backend_profile_id(db, project_id)} if module == "backend" else {}
            job = enqueue(project_id, payload(test_case_ids=ids, **login), current_user=user, db=db)
            run_id = (job.result_reference or {}).get("run_id")
            if run_id:
                yield int(run_id)


def start_schedule(db: Session, schedule: TestSchedule) -> None:
    """Queue the runs and note what was started. Raises nothing: a schedule that cannot start says why in last_note."""
    from fastapi import HTTPException

    schedule_id, project_id = schedule.id, schedule.project_id
    user = db.get(User, schedule.created_by)
    run_ids: list[int] = []
    note = None
    try:
        if user is None or not user.is_active:
            raise PermissionError("The user who made this schedule is no longer active.")
        for run_id in start_approved_tests(db, project_id, user):
            run_ids.append(run_id)
        if not run_ids:
            note = "Nothing to run: the project has no approved test that leaves data unchanged."
    except Exception as exc:  # noqa: BLE001 - shown to the user on the schedule
        db.rollback()
        logger.warning("Schedule %s could not start", schedule_id, exc_info=True)
        reason = exc.detail if isinstance(exc, HTTPException) else str(exc)
        note = f"Could not start: {reason}"[:255]
    schedule = db.get(TestSchedule, schedule_id)
    if schedule is not None:
        schedule.last_run_at, schedule.last_run_ids, schedule.last_note = utc_now(), run_ids, note
        db.commit()


def run_due_schedules(db: Session, now: datetime | None = None) -> int:
    """Start each schedule whose time has come, once, even with several workers. A missed time is not made up for twice."""
    now = now or utc_now()
    started = 0
    for schedule in db.query(TestSchedule).filter(TestSchedule.is_active.is_(True), TestSchedule.next_run_at <= now).limit(50).all():
        due = schedule.next_run_at
        claimed = (
            db.query(TestSchedule)
            .filter(TestSchedule.id == schedule.id, TestSchedule.next_run_at == due, TestSchedule.is_active.is_(True))
            .update({"next_run_at": next_time(schedule, now)}, synchronize_session=False)
        )
        db.commit()
        if claimed:
            start_schedule(db, schedule)
            started += 1
    return started


_ticking = threading.Event()


def start_ticking(every_s: float = 30.0) -> None:
    """Called once in each worker process that takes jobs."""
    if _ticking.is_set():
        return
    _ticking.set()

    def loop() -> None:
        wait = threading.Event()
        while True:
            wait.wait(every_s)
            try:
                with SessionLocal() as db:
                    run_due_schedules(db)
            except Exception:  # noqa: BLE001 - a database that is away for a moment must not end the schedules
                logger.warning("Schedules could not be checked", exc_info=True)

    threading.Thread(target=loop, name="test-schedules", daemon=True).start()
