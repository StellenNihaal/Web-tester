"""Schedules: the approved tests of a project, run again and again."""
from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.database.base import utc_now
from app.database.session import get_db
from app.models.chat import TestSchedule
from app.models.project import Project
from app.models.user import User
from app.schemas.chat import ScheduleResponse, ScheduleWrite
from app.security.access_control import get_current_user, record_audit_event, usable_projects, verify_project_access
from app.services.test_schedules import next_time, start_schedule

router = APIRouter(prefix="/api/v1", tags=["schedules"])


def _response(schedule: TestSchedule) -> ScheduleResponse:
    answer = ScheduleResponse.model_validate(schedule)
    answer.project_name = schedule.project.name
    return answer


def _schedule(schedule_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> TestSchedule:
    schedule = db.get(TestSchedule, schedule_id)
    if schedule is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Schedule not found")
    verify_project_access(schedule.project, current_user)
    return schedule


def _audit(db: Session, user: User, schedule: TestSchedule, action: str) -> None:
    record_audit_event(
        db, user_id=user.id, project_id=schedule.project_id, action=f"schedule.{action}", entity_type="test_schedule",
        entity_id=schedule.id, metadata={"frequency": schedule.frequency, "active": schedule.is_active},
    )


@router.get("/schedules", response_model=list[ScheduleResponse])
def list_schedules(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> list[ScheduleResponse]:
    query = db.query(TestSchedule).join(Project).filter(usable_projects(current_user))
    return [_response(s) for s in query.order_by(TestSchedule.id.desc())]


@router.post("/projects/{project_id}/schedules", response_model=ScheduleResponse, status_code=status.HTTP_201_CREATED)
def create_schedule(
    project_id: int, payload: ScheduleWrite, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> ScheduleResponse:
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")
    verify_project_access(project, current_user)
    schedule = TestSchedule(project_id=project_id, created_by=current_user.id, last_run_ids=[], **payload.model_dump())
    schedule.next_run_at = next_time(schedule, utc_now())
    db.add(schedule)
    db.flush()
    _audit(db, current_user, schedule, "created")
    db.commit()
    return _response(schedule)


@router.put("/schedules/{schedule_id}", response_model=ScheduleResponse)
def change_schedule(
    payload: ScheduleWrite, schedule: TestSchedule = Depends(_schedule), current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> ScheduleResponse:
    for field, value in payload.model_dump().items():
        setattr(schedule, field, value)
    schedule.next_run_at = next_time(schedule, utc_now())
    _audit(db, current_user, schedule, "changed")
    db.commit()
    return _response(schedule)


@router.post("/schedules/{schedule_id}/run", response_model=ScheduleResponse)
def run_schedule_now(schedule: TestSchedule = Depends(_schedule), db: Session = Depends(get_db)) -> ScheduleResponse:
    start_schedule(db, schedule)
    db.refresh(schedule)
    return _response(schedule)


@router.delete("/schedules/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_schedule(
    schedule: TestSchedule = Depends(_schedule), current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> Response:
    _audit(db, current_user, schedule, "deleted")
    db.delete(schedule)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
