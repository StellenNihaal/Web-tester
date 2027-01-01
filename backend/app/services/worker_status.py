"""Is a test worker running? Remote control is switched off in the workers, so Celery's own ping never gets an answer."""
from datetime import timedelta

import redis
from sqlalchemy.orm import Query, Session

from app.config import settings
from app.database.base import utc_now
from app.models.job import BackgroundJob

_WAITS_AT_MOST_S = 5  # an idle worker asks the queue again every second


def _one_waits(queue: redis.Redis) -> bool:
    number = str(queue.connection_pool.connection_kwargs.get("db", 0))
    return any(
        c.get("cmd") == "brpop" and c.get("db") == number and int(c.get("idle", 0)) <= _WAITS_AT_MOST_S
        for c in queue.client_list()
    )


def jobs_at_work(db: Session) -> Query:
    """A worker in the middle of a job does not ask the queue, but its job has a fresh heartbeat."""
    since = utc_now() - timedelta(seconds=settings.JOB_HEARTBEAT_INTERVAL_S * 3)
    return db.query(BackgroundJob.id).filter(BackgroundJob.status == "running", BackgroundJob.updated_at >= since)


def worker_is_running(queue: redis.Redis, db: Session) -> bool:
    return _one_waits(queue) or jobs_at_work(db).first() is not None
