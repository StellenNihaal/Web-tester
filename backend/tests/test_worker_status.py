"""GET /health says whether a test worker runs, although the workers answer no Celery ping."""
from datetime import timedelta
from types import SimpleNamespace

import pytest

from app.services import worker_status


class Queue:
    connection_pool = SimpleNamespace(connection_kwargs={"db": 1})

    def __init__(self, *clients):
        self.clients = [dict(zip(("db", "cmd", "idle"), c)) for c in clients]

    def client_list(self):
        return self.clients


@pytest.mark.parametrize(
    ("clients", "running"),
    [
        ([("1", "brpop", "0")], True),
        ([("1", "ping", "0"), ("1", "brpop", "3")], True),
        ([], False),
        ([("1", "ping", "0")], False),
        ([("0", "brpop", "0")], False),  # the worker of another app
        ([("1", "brpop", "40")], False),  # a connection that was left behind
    ],
)
def test_an_idle_worker_waits_on_the_queue(clients, running) -> None:
    assert worker_status._one_waits(Queue(*clients)) is running


def test_a_busy_worker_is_known_by_the_heartbeat_of_its_job() -> None:
    from app.database.base import utc_now
    from app.database.session import SessionLocal
    from app.models.job import BackgroundJob
    from app.models.project import Project
    from app.models.user import User

    with SessionLocal() as db:
        user = User(email="worker-status@example.com", hashed_password="!", role="tester")
        db.add(user)
        db.flush()
        project = Project(owner_id=user.id, name="W", base_url="https://example.com", allowed_domains=["example.com"], environment_type="staging")
        db.add(project)
        db.flush()
        job = BackgroundJob(project_id=project.id, user_id=user.id, job_type="frontend_execution", status="running", updated_at=utc_now())
        db.add(job)
        db.flush()
        assert (job.id,) in worker_status.jobs_at_work(db).all()
        assert worker_status.worker_is_running(Queue(), db) is True
        job.updated_at = utc_now() - timedelta(minutes=10)
        db.flush()
        assert (job.id,) not in worker_status.jobs_at_work(db).all()
        db.rollback()  # nothing of this is kept
