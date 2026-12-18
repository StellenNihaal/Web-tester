"""Starts a private Redis server, the API and Celery workers as separate processes, for integration tests.

Nothing here is mocked. Redis runs on its own port with its own data folder, so a Redis, API or worker that
somebody is using on this computer is never touched, and an outage can be simulated safely. The processes use
the same database as the tests, which must be web_tester_test.
"""

import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import redis
from celery import Celery

BACKEND_DIR = Path(__file__).resolve().parents[1]
WINDOWS = os.name == "nt"


def find_redis_server() -> str | None:
    """WEBTESTER_REDIS_SERVER, then PATH, then the copy that Start-Redis.ps1 uses."""
    configured = os.environ.get("WEBTESTER_REDIS_SERVER") or shutil.which("redis-server")
    portable = sorted((Path.home() / "webtester" / "redis").glob("*/redis-server.exe"))
    return configured or (str(portable[-1]) if portable else None)


def wait_for(check, *, timeout: float = 30, message: str = "condition", interval: float = 0.1):
    """The first truthy result of check()."""
    deadline = time.monotonic() + timeout
    while True:
        result = check()
        if result:
            return result
        if time.monotonic() > deadline:
            raise AssertionError(f"Timed out after {timeout}s waiting for {message}. Last value: {result!r}")
        time.sleep(interval)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _end_tree(process: subprocess.Popen) -> None:
    """End a process and everything it started, at once and without any cleanup."""
    if process.poll() is None:
        if WINDOWS:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)
        else:
            os.killpg(process.pid, signal.SIGKILL)
    process.wait(timeout=20)


class Worker:
    """One Celery worker process, started with the documented command."""

    def __init__(self, pipeline: "Pipeline", number: int) -> None:
        self.log_path = pipeline.dir / f"worker-{number}.log"
        self.pid_file = pipeline.dir / f"worker-{number}.pid"
        self.process = pipeline.spawn(
            [
                sys.executable, "-m", "celery", "-A", "app.workers.celery_app:celery_app", "worker",
                "-Q", "celery", "--loglevel=info", "--pool=solo", "-n", f"test{number}@%h",
                "--pidfile", str(self.pid_file),
            ],
            self.log_path,
        )

    @property
    def log(self) -> str:
        return self.log_path.read_text(encoding="utf-8", errors="replace")

    @property
    def pid(self) -> int:
        """The process that executes the jobs (on Windows, Popen starts it through a small launcher)."""
        return int(self.pid_file.read_text().strip())

    def wait_ready(self) -> "Worker":
        def ready() -> bool:
            assert self.process.poll() is None, f"The worker stopped:\n{self.log[-3000:]}"
            return " ready." in self.log

        wait_for(ready, timeout=60, message="the worker to be ready")
        return self

    def kill(self) -> None:
        _end_tree(self.process)

    def suspend(self) -> None:
        self._signal("NtSuspendProcess", "SIGSTOP")

    def resume(self) -> None:
        self._signal("NtResumeProcess", "SIGCONT")

    def _signal(self, windows_call: str, posix_signal: str) -> None:
        if not WINDOWS:
            os.kill(self.pid, getattr(signal, posix_signal))
            return
        import ctypes

        kernel, ntdll = ctypes.WinDLL("kernel32"), ctypes.WinDLL("ntdll")
        kernel.OpenProcess.restype = ctypes.c_void_p
        handle = ctypes.c_void_p(kernel.OpenProcess(0x0800, False, self.pid))  # PROCESS_SUSPEND_RESUME
        assert handle.value, "Cannot open the worker process."
        try:
            assert getattr(ntdll, windows_call)(handle) == 0
        finally:
            kernel.CloseHandle(handle)


class Pipeline:
    """Redis + API + workers. Use start() and stop()."""

    def __init__(self, directory: Path, redis_server: str) -> None:
        self.dir = directory
        self.storage = directory / "storage"
        self._redis_dir = directory / "redis"
        for folder in (self.storage, self._redis_dir):
            folder.mkdir()
        self._redis_server = redis_server
        self._redis: subprocess.Popen | None = None
        self._redis_port = _free_port()
        self._api: subprocess.Popen | None = None
        self.api_url = f"http://127.0.0.1:{_free_port()}"
        self.redis_url = f"redis://127.0.0.1:{self._redis_port}/0"
        self.workers: list[Worker] = []
        self._started_workers = 0
        self.redis = redis.Redis.from_url(self.redis_url, socket_connect_timeout=2, decode_responses=True)
        self.env = {
            **os.environ,
            "REDIS_URL": self.redis_url,
            "STORAGE_DIR": str(self.storage),
            "ALLOW_LOCAL_TARGETS": "true",  # the website under test is on 127.0.0.1
            "RAG_ENABLED": "false",
            "GEMINI_API_KEY": "",  # nothing may leave this computer
            "DEBUG": "false",
            "PYTHONUNBUFFERED": "1",
            "JOB_HEARTBEAT_INTERVAL_S": "1",
        }

    def spawn(self, command: list[str], log_path: Path, cwd: Path = BACKEND_DIR) -> subprocess.Popen:
        with open(log_path, "ab") as log:
            return subprocess.Popen(
                command, cwd=cwd, env=self.env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW if WINDOWS else 0, start_new_session=not WINDOWS,
            )

    def start(self) -> None:
        self.start_redis()
        self._api = self.spawn(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port",
             self.api_url.rsplit(":", 1)[1]],
            self.dir / "api.log",
        )

        def answering() -> bool:
            assert self._api.poll() is None, (self.dir / "api.log").read_text(errors="replace")[-3000:]
            try:
                return httpx.get(f"{self.api_url}/openapi.json", timeout=5).status_code == 200
            except httpx.TransportError:
                return False

        wait_for(answering, timeout=60, message="the API to answer")

    def stop(self) -> None:
        self.stop_workers()
        if self._api is not None:
            _end_tree(self._api)
        if self._redis is not None:
            _end_tree(self._redis)

    def start_redis(self) -> None:
        # Started from its data folder: the Windows build does not understand C:\ paths in options.
        self._redis = self.spawn(
            [self._redis_server, "--bind", "127.0.0.1", "--port", str(self._redis_port), "--appendonly", "yes"],
            self.dir / "redis.log", cwd=self._redis_dir,
        )

        def answering() -> bool:
            try:
                return self.redis.ping()
            except redis.RedisError:
                return False

        wait_for(answering, message="Redis to answer")

    def stop_redis(self) -> None:
        """A Redis outage. Its data is on disk and is there again after start_redis()."""
        try:
            self.redis.shutdown(save=True)
        except redis.RedisError:
            pass
        self._redis.wait(timeout=20)

    @property
    def redis_running(self) -> bool:
        return self._redis is not None and self._redis.poll() is None

    def start_worker(self) -> Worker:
        self._started_workers += 1
        worker = Worker(self, self._started_workers)
        self.workers.append(worker)
        return worker.wait_ready()

    def stop_workers(self) -> None:
        for worker in self.workers:
            worker.kill()
        self.workers.clear()

    def deliver(self, task_name: str, *args, task_id: str | None = None) -> None:
        """Put a task message on the real queue, as a duplicate delivery does."""
        with Celery(broker=self.redis_url) as producer:
            producer.send_task(task_name, args=args, task_id=task_id)

    def expire_unacknowledged(self) -> int:
        """Make Redis treat messages held by a dead worker as overdue, instead of waiting one hour.

        The worker then puts them back on the queue by itself (kombu's visibility timeout).
        """
        held = self.redis.zrange("unacked_index", 0, -1)
        if held:
            self.redis.zadd("unacked_index", {tag: 1 for tag in held})
        return len(held)

    def queued(self) -> int:
        return self.redis.llen("celery")

    def idle(self) -> bool:
        """Every message was taken from the queue and acknowledged."""
        return self.queued() == 0 and self.redis.hlen("unacked") == 0
