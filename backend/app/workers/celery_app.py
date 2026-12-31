import time
import redis
from celery import Celery, Task
from celery.signals import worker_ready
from kombu.exceptions import OperationalError as BrokerUnavailableError
from kombu.transport.redis import Channel as _KombuRedisChannel
from kombu.transport.redis import QoS as _KombuRedisQoS
from redis.exceptions import ResponseError as _RedisResponseError

from app.config import settings

# Windows Redis 3.x does not support Redis 6.2+ `ZRANGE ... BYSCORE` used by Kombu's restore_visible,
# nor `TIME` followed by write commands / `ZADD ... GT` in Kombu 5.7+ binding Lua scripts.
_orig_restore_visible = _KombuRedisQoS.restore_visible
_orig_refresh_binding = _KombuRedisChannel._refresh_binding.func
_orig_sweep_bindings = _KombuRedisChannel._sweep_bindings.func


def _is_legacy_redis() -> bool:
    try:
        r = redis.Redis.from_url(settings.REDIS_URL, socket_connect_timeout=1.5)
        ver_str = str(r.info("server").get("redis_version") or "")
        parts = tuple(int(p) for p in ver_str.split(".")[:2] if p.isdigit())
        return bool(parts and parts < (6, 2))
    except Exception:
        return False


_LEGACY_REDIS_3X = _is_legacy_redis()


def _compat_restore_visible(self, *args, **kwargs):
    try:
        return _orig_restore_visible(self, *args, **kwargs)
    except _RedisResponseError as exc:
        if "value is not an integer" in str(exc):
            return None
        raise


def _compat_refresh_binding(self):
    if _LEGACY_REDIS_3X:
        def _legacy_runner(*, keys, args, client=None):
            c = client if client is not None else self._create_client()
            c.sadd(keys[0], args[0])
            deadline = int(time.time() * 1000) + int(args[2])
            c.zadd(keys[1], {args[1]: deadline})
            return None

        return _legacy_runner

    script = _orig_refresh_binding(self)

    def _runner(*, keys, args, client=None):
        try:
            return script(keys=keys, args=args, client=client)
        except _RedisResponseError as exc:
            msg = str(exc).lower()
            if "non deterministic" in msg or "syntax error" in msg or "unknown" in msg:
                c = client if client is not None else self._create_client()
                c.sadd(keys[0], args[0])
                deadline = int(time.time() * 1000) + int(args[2])
                c.zadd(keys[1], {args[1]: deadline})
                return None
            raise

    return _runner


def _compat_sweep_bindings(self):
    if _LEGACY_REDIS_3X:
        def _legacy_runner(*, keys, args, client=None):
            c = client if client is not None else self._create_client()
            now_ms = int(time.time() * 1000)
            overdue = c.zrangebyscore(keys[0], "-inf", now_ms, start=0, num=int(args[2]))
            for exchange in overdue:
                ex_str = exchange.decode("utf-8") if isinstance(exchange, bytes) else str(exchange)
                if not c.exists(f"{args[1]}{ex_str}"):
                    c.delete(f"{args[0]}{ex_str}")
                c.zrem(keys[0], exchange)
            return len(overdue)

        return _legacy_runner

    script = _orig_sweep_bindings(self)

    def _runner(*, keys, args, client=None):
        try:
            return script(keys=keys, args=args, client=client)
        except _RedisResponseError as exc:
            msg = str(exc).lower()
            if "non deterministic" in msg or "syntax error" in msg or "unknown" in msg:
                c = client if client is not None else self._create_client()
                now_ms = int(time.time() * 1000)
                overdue = c.zrangebyscore(keys[0], "-inf", now_ms, start=0, num=int(args[2]))
                for exchange in overdue:
                    ex_str = exchange.decode("utf-8") if isinstance(exchange, bytes) else str(exchange)
                    if not c.exists(f"{args[1]}{ex_str}"):
                        c.delete(f"{args[0]}{ex_str}")
                    c.zrem(keys[0], exchange)
                return len(overdue)
            raise

    return _runner


_KombuRedisQoS.restore_visible = _compat_restore_visible
_KombuRedisChannel._refresh_binding = property(_compat_refresh_binding)
_KombuRedisChannel._sweep_bindings = property(_compat_sweep_bindings)


class PipelineTask(Task):
    """Checks that Redis answers before publishing.

    Otherwise Celery retries its result store for about a minute, and the API request hangs that long.
    """

    abstract = True

    def apply_async(self, *args, **kwargs):
        if not self.app.conf.task_always_eager:
            try:
                with redis.Redis.from_url(
                    settings.REDIS_URL, socket_connect_timeout=2, socket_timeout=2, retry=None
                ) as client:
                    client.ping()
            except redis.RedisError as exc:
                raise BrokerUnavailableError("The job queue (Redis) does not answer.") from exc
        return super().apply_async(*args, **kwargs)


celery_app = Celery(
    "web_tester",
    task_cls=PipelineTask,
    broker=settings.REDIS_URL,
    backend=settings.REDIS_URL,
    include=[
        "app.workers.frontend_worker",
        "app.workers.backend_worker",
        "app.workers.jobs_worker",
    ],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    worker_max_memory_per_child=settings.WORKER_MAX_MEMORY_PER_CHILD_KB,
    task_time_limit=settings.MAX_EXECUTION_DURATION_S,
    task_soft_time_limit=max(60, settings.MAX_EXECUTION_DURATION_S - 60),
    worker_enable_remote_control=False,
)


@worker_ready.connect
def _start_test_schedules(**_kwargs) -> None:
    from app.services.test_schedules import start_ticking

    start_ticking()
