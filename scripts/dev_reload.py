"""Runs the API or the Celery worker and restarts it by itself when backend code changes.

Run it from the backend folder (local development only):
    ..\\.venv\\Scripts\\python.exe ..\\scripts\\dev_reload.py api --port 8000
    ..\\.venv\\Scripts\\python.exe ..\\scripts\\dev_reload.py worker

- New code is imported in a separate process first. If it has an error, the old version keeps running.
- The old version stops only when it is idle, so a running job or request is never cut off.
- Settings (environment variables) are read once; changing those still needs a manual restart.
"""
import argparse
import asyncio
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

CHECKS = {"api": "import app.main", "worker": "from app.workers.celery_app import celery_app as c; c.loader.import_default_modules()"}


def keep_window_running() -> None:
    """On Windows, a click into the console selects text and pauses the program until Esc is pressed. Turn that off."""
    if os.name != "nt":
        return
    import ctypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetStdHandle.restype = ctypes.c_void_p
    window = ctypes.c_void_p(kernel.GetStdHandle(-10))
    mode = ctypes.c_uint32()
    if kernel.GetConsoleMode(window, ctypes.byref(mode)):  # fails harmlessly when there is no window
        kernel.SetConsoleMode(window, (mode.value & ~0x40) | 0x80)  # quick edit off, extended flags on


def log(message: str) -> None:
    print(f"[reload] {message}", flush=True)


# ---------- the service itself (child process)


def run_api(port: int, stop_file: Path) -> None:
    import uvicorn

    from app.main import app

    active = 0

    async def counted(scope, receive, send):
        nonlocal active
        if scope["type"] != "http":
            return await app(scope, receive, send)
        active += 1
        try:
            await app(scope, receive, send)
        finally:
            active -= 1

    async def serve() -> None:
        async def leave_when_idle() -> None:
            while active or not stop_file.exists():
                await asyncio.sleep(0.2)
            # A normal shutdown waits for open browser connections and can hang; nothing is running here.
            os._exit(0)

        watcher = asyncio.create_task(leave_when_idle())
        try:
            await uvicorn.Server(uvicorn.Config(counted, host="127.0.0.1", port=port)).serve()
        finally:
            watcher.cancel()

    asyncio.run(serve())


def run_worker(stop_file: Path) -> None:
    from celery.worker import state

    from app.workers.celery_app import celery_app

    def ask_to_stop() -> None:
        while not stop_file.exists():
            time.sleep(0.5)
        state.should_stop = 0  # Celery's own clean stop: finishes the current job, returns waiting ones

    threading.Thread(target=ask_to_stop, daemon=True).start()
    celery_app.worker_main(["worker", "-Q", "celery", "--loglevel=info", "--pool=solo"])


# ---------- the watcher (parent process)


def supervise(service: str, port: int) -> None:
    from watchfiles import PythonFilter, watch

    root = Path.cwd()
    if not (root / "app").is_dir():
        sys.exit("Run this from the backend folder.")
    stop_file = Path(tempfile.gettempdir()) / f"webtester-{service}-{os.getpid()}.stop"

    def start() -> subprocess.Popen:
        stop_file.unlink(missing_ok=True)
        return subprocess.Popen(
            [sys.executable, __file__, service, "--port", str(port), "--stop-file", str(stop_file)]
        )

    process = start()
    reported_dead = False
    try:
        # Waits until files have been quiet for a second, so one edit of many files is one restart.
        for changes in watch(
            root / "app",
            watch_filter=PythonFilter(ignore_paths=[root / "app" / "database" / "migrations"]),
            debounce=10_000,
            step=1_000,
            rust_timeout=1_000,
            yield_on_timeout=True,
        ):
            if not changes:
                if process.poll() is not None and not reported_dead:
                    reported_dead = True
                    log(f"The {service} stopped (code {process.returncode}). It starts again at the next code change.")
                continue
            log(f"Code changed: {', '.join(sorted({Path(path).name for _, path in changes})[:5])}")
            check = subprocess.run([sys.executable, "-c", CHECKS[service]], capture_output=True, text=True)
            if check.returncode != 0:
                log("The new code has an error, so the old version keeps running:")
                print("\n".join(check.stderr.strip().splitlines()[-6:]), flush=True)
                continue
            if process.poll() is None:
                log("Switching to the new code as soon as the current work is finished.")
                stop_file.touch()
                process.wait()
            process = start()
            reported_dead = False
            log(f"The {service} now runs the new code.")
    except KeyboardInterrupt:
        pass
    finally:
        # Ctrl+C reaches the service too; a second Ctrl+C ends the wait.
        stop_file.touch()
        try:
            process.wait()
        finally:
            stop_file.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("service", choices=["api", "worker", "window"], help="window: only stop clicks from pausing it")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--stop-file", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    sys.path.insert(0, os.getcwd())
    keep_window_running()
    if args.service == "window":
        pass
    elif args.stop_file is None:
        supervise(args.service, args.port)
    elif args.service == "api":
        run_api(args.port, args.stop_file)
    else:
        run_worker(args.stop_file)
