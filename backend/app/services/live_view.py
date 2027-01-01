"""What the browser of a job shows right now: one small picture per job, each replacing the one before.

An exploration takes a picture of each page. A test run is filmed: Chromium sends a picture whenever the page changes.
Between two tests the status says which test comes next, and its old picture is gone, so a picture always belongs to
the test that the status names.
The pictures of a test run are deleted when it ends, because its tests may be signed in; the evidence is kept elsewhere.
"""
import base64
import json
import logging
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlsplit

from app.config import settings
from app.security.redaction import redact_sensitive_data, redact_url

logger = logging.getLogger(__name__)

KEEP_S = 24 * 3600
WATCHED_S = 10  # somebody looks when a picture was asked for so recently
FRAME_GAP_S = 0.08
KEPT_LINES = 40  # of the network and of the console
PICTURE = {"format": "jpeg", "quality": 75, "maxWidth": 1600, "maxHeight": 1000, "everyNthFrame": 1}

_job: ContextVar[int | None] = ContextVar("live_view_job", default=None)


def _folder() -> Path:
    return Path(settings.STORAGE_DIR).resolve() / "live"


def live_view_path(job_id: int) -> Path:
    return _folder() / f"{int(job_id)}.jpg"


def _status_path(job_id: int) -> Path:
    return _folder() / f"{int(job_id)}.json"


def _watch_path(job_id: int) -> Path:
    return _folder() / f"{int(job_id)}.watch"


def prepare(job_id: int) -> Path:
    """Where this job puts its picture. Everything from before yesterday is deleted."""
    folder = _folder()
    folder.mkdir(parents=True, exist_ok=True)
    for pattern in ("*.jpg", "*.json", "*.watch"):
        for old in folder.glob(pattern):
            try:
                if time.time() - old.stat().st_mtime > KEEP_S:
                    old.unlink()
            except OSError:
                continue
    return live_view_path(job_id)


def _write(path: Path, content: bytes) -> None:
    part = path.with_suffix(f"{path.suffix}.part")
    part.write_bytes(content)
    for left in (2, 1, 0):  # a reader never sees half a picture
        try:
            part.replace(path)
            return
        except PermissionError:  # Windows, while somebody reads it
            if not left:
                raise
            time.sleep(0.01)


def show(page: Any, path: Path) -> None:
    """Never a reason for a crawl to fail."""
    try:
        _write(path, page.screenshot(type="jpeg", quality=55, timeout=4000))
    except Exception as exc:  # noqa: BLE001
        logger.debug("No live picture: %s", type(exc).__name__)


def watch(job_id: int) -> None:
    """Somebody is watching."""
    try:
        if _folder().is_dir():
            _watch_path(job_id).touch()
    except OSError:
        pass


def read_picture(job_id: int) -> bytes | None:
    """Also notes that somebody is watching."""
    watch(job_id)
    for _ in range(3):
        try:
            return live_view_path(job_id).read_bytes()
        except FileNotFoundError:
            return None
        except OSError:  # Windows, while the next picture replaces this one
            time.sleep(0.02)
    return None


def _version(path: Path) -> str | None:
    """Changes with every picture or status."""
    try:
        return str(path.stat().st_mtime_ns)
    except OSError:
        return None


def picture_version(job_id: int) -> str | None:
    return _version(live_view_path(job_id))


def status_version(job_id: int) -> str | None:
    return _version(_status_path(job_id))


def read_status(job_id: int) -> dict[str, Any] | None:
    try:
        return json.loads(_status_path(job_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


# --- Filming a test run --------------------------------------------------------------------------

@contextmanager
def recording(job_id: int) -> Iterator[None]:
    """While this is open, tests that run in this thread are filmed for that job."""
    prepare(job_id)
    token = _job.set(job_id)
    try:
        yield
    finally:
        _job.reset(token)
        for path in (live_view_path(job_id), _status_path(job_id), _watch_path(job_id)):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                logger.debug("A live picture could not be deleted")


def announce(test_case_id: int, title: str, steps: int) -> None:
    """This test is next. Its browser may take a while to open, for example when it logs in first."""
    job_id = _job.get()
    if job_id is None:
        return
    try:
        live_view_path(job_id).unlink(missing_ok=True)
    except OSError:  # somebody reads it; the first picture of the test replaces it
        logger.debug("The picture of the test before could not be deleted")
    _save_status(job_id, {"test_case_id": test_case_id, "title": title, "step": 0, "steps": steps, "label": "Opening the browser", "phase": "opening"})


def _save_status(job_id: int, status: dict[str, Any]) -> None:
    try:
        _write(_status_path(job_id), json.dumps(redact_sensitive_data(status)).encode())
    except Exception as exc:  # noqa: BLE001
        logger.debug("The live step was not noted: %s", type(exc).__name__)


class _Writer(threading.Thread):
    """Saves the newest picture, at most one per FRAME_GAP_S. The last one is never left out: it is what stays in view."""

    def __init__(self, path: Path) -> None:
        super().__init__(daemon=True, name="live-view")
        self.path = path
        self.newest: bytes | None = None
        self.ready, self.ended = threading.Event(), threading.Event()

    def put(self, picture: bytes) -> None:
        self.newest = picture
        self.ready.set()

    def run(self) -> None:
        while True:
            self.ready.wait()
            self.ready.clear()
            picture, self.newest = self.newest, None
            if picture is not None:
                try:
                    _write(self.path, picture)
                except OSError as exc:
                    logger.debug("A live picture was lost: %s", type(exc).__name__)
            if self.ended.wait(FRAME_GAP_S) and self.newest is None:
                return

    def stop(self) -> None:
        self.ended.set()
        self.ready.set()
        self.join(2)


class Film:
    """The pictures and the current step of one test. Never a reason for a test to fail."""

    def __init__(
        self, page: Any, job_id: int, *, test_case_id: int, title: str, steps: int,
        responses: list[dict[str, Any]] | None = None, console: list[Any] | None = None,
    ) -> None:
        """`responses` and `console` are the lists that the test fills while it runs."""
        self.page, self.job_id = page, job_id
        self.responses, self.console = responses if responses is not None else [], console if console is not None else []
        self.began = self.step_began = time.monotonic()
        self.log: list[dict[str, Any]] = []
        self.status: dict[str, Any] = {"test_case_id": test_case_id, "title": title, "step": 0, "steps": steps, "label": "Opening the page", "phase": "running"}
        self.writer = _Writer(live_view_path(job_id))
        self.writer.start()
        self.session: Any = None
        self._say()
        try:
            self.session = page.context.new_cdp_session(page)
            self.session.on("Page.screencastFrame", self._frame)
            self._refresh()
        except Exception:  # noqa: BLE001 - Firefox and WebKit have no film, only a picture per step
            self.session = None

    def _frame(self, event: dict[str, Any]) -> None:
        try:
            if self.page.url != "about:blank":  # the empty window before the first page
                self.writer.put(base64.b64decode(event["data"]))
            self.session.send("Page.screencastFrameAck", {"sessionId": event["sessionId"]})
        except Exception as exc:  # noqa: BLE001
            logger.debug("A live picture was lost: %s", type(exc).__name__)

    def _refresh(self) -> None:
        """Begin the film again: Chromium then sends the page as it is now. It leaves out the last of many quick changes."""
        if self.session is None:
            return
        try:
            self.session.send("Page.stopScreencast")
            self.session.send("Page.startScreencast", PICTURE)
        except Exception as exc:  # noqa: BLE001 - the page crashed
            logger.debug("The film did not go on: %s", type(exc).__name__)

    def _say(self) -> None:
        try:
            url = redact_url(self.page.url) if self.page.url != "about:blank" else ""
            data = {
                **self.status, "url": url.split("?")[0], "seconds": round(time.monotonic() - self.began, 1), "log": self.log,
                "network": [
                    {"method": r.get("method") or "GET", "url": str(r.get("url") or "").split("?")[0][:200], "status": r.get("status"), "kind": r.get("resource_type") or ""}
                    for r in self.responses[-KEPT_LINES:]
                ],
                "console": [str(e.get("message") or "" if isinstance(e, dict) else e)[:300] for e in self.console[-KEPT_LINES:]],
            }
            _save_status(self.job_id, data)
        except Exception as exc:  # noqa: BLE001
            logger.debug("The live step was not noted: %s", type(exc).__name__)

    def step(self, number: int, label: str) -> None:
        self.status |= {"step": number, "label": label}
        self.step_began = time.monotonic()
        self._say()
        self._refresh()
        if self.session is None:
            show(self.page, live_view_path(self.job_id))

    def done(self, number: int, status: str) -> None:
        """`status` is passed, failed or error."""
        ended = time.monotonic()
        self.log.append({
            "step": number, "status": status, "at": round(self.step_began - self.began, 2), "ms": int((ended - self.step_began) * 1000),
            "url": self._path(),
        })
        self._say()
        self._refresh()

    def finish(self) -> None:
        """The browser closes now. What the test means may still be looked at for some seconds."""
        if self.status["phase"] == "ended":
            return
        try:
            if self.session is not None:
                self.session.send("Page.stopScreencast")
        except Exception as exc:  # noqa: BLE001 - the page crashed
            logger.debug("The film was not stopped: %s", type(exc).__name__)
        self.writer.stop()
        self.status |= {"phase": "ended", "label": "Checking the result"}
        self._say()

    def _path(self) -> str:
        try:
            return urlsplit(self.page.url).path or "/"
        except Exception:  # noqa: BLE001
            return ""

    def watched(self) -> bool:
        try:
            return time.time() - _watch_path(self.job_id).stat().st_mtime < WATCHED_S
        except OSError:
            return False


def film(page: Any, **about: Any) -> Film | None:
    """None when this test does not belong to a job."""
    job_id = _job.get()
    return Film(page, job_id, **about) if job_id is not None else None
