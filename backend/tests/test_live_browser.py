"""A browser in the app: logging in by hand, and watching a test while it runs."""
import base64
import http.server
import json
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from playwright.sync_api import sync_playwright

from app.automation import live_login
from app.automation.auth_manager import AuthManager
from app.config import settings
from app.database.session import SessionLocal
from app.models.auth_profile import AuthProfile
from app.models.project import Project
from app.models.user import User
from app.security.credential_vault import build_ai_safe_auth_summary, decrypt_credentials
from app.services import live_view, quick_answer
from tests.test_authenticated_workflow import (  # noqa: F401 - fixtures of the test website
    Site, _add_login, _server, db, project_id, site,
)


class Window:
    """What the dialog in the browser does."""

    def __init__(self, client: TestClient, project_id: int, profile_id: int | None = None) -> None:
        self.client, self.path = client, f"/api/v1/projects/{project_id}/live-login"
        answer = client.post(self.path, json={"profile_id": profile_id})
        assert answer.status_code == 201, answer.text
        self.now = answer.json()
        self.pictures = 0

    def until(self, wanted, limit: float = 30) -> dict:
        end = time.monotonic() + limit
        while time.monotonic() < end:
            if wanted(self.now):
                return self.now
            self.now = self.client.get(f"{self.path}/{self.now['id']}", params={"after": self.now["version"]}).json()
            if self.now["picture"]:
                assert base64.b64decode(self.now["picture"])[:2] == b"\xff\xd8"
                self.pictures += 1
        raise AssertionError({**self.now, "picture": None})

    def do(self, *events: dict) -> None:
        answer = self.client.post(f"{self.path}/{self.now['id']}/events", json={"events": list(events)})
        assert answer.status_code == 204, answer.text

    def save(self) -> None:
        assert self.client.post(f"{self.path}/{self.now['id']}/save").status_code == 204


def is_open(state: dict) -> bool:
    return state["state"] == "open"


def test_a_person_logs_in_and_the_login_is_kept(client, db, site: Site, project_id: int) -> None:
    site.accounts["user@example.com"] = "Right#Pass1"
    profile = _add_login(db, project_id, site.url)
    window = Window(client, project_id, profile.id)
    window.until(is_open)
    window.until(lambda s: window.pictures > 0)
    time.sleep(2)  # the saved account is typed in
    window.save()  # too early
    window.until(lambda s: "still asks" in s["message"])
    window.do({"type": "key", "key": "Enter"})
    state = window.until(lambda s: s["signed_in"])
    assert state["url"].endswith("/dashboard")
    window.save()
    state = window.until(lambda s: s["state"] in ("saved", "failed"), 60)
    assert state["state"] == "saved", state["message"]
    assert "Right#Pass1" not in json.dumps(state)
    db.rollback()
    assert AuthManager(db).session_works(db.get(AuthProfile, profile.id), db.get(Project, project_id), allow_local=True)


def test_without_a_saved_login_one_is_made_that_has_no_password(client, db, site: Site, project_id: int) -> None:
    site.accounts["me@example.com"] = "Mine#Pass1"
    db.get(Project, project_id).base_url = f"{site.url}/login"
    db.commit()
    window = Window(client, project_id)
    window.until(is_open)
    window.until(lambda s: window.pictures > 0)
    window.save()
    window.until(lambda s: bool(s["message"]))
    assert db.query(AuthProfile).filter_by(project_id=project_id).count() == 0
    with sync_playwright() as p:  # where the fields are
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        page.goto(f"{site.url}/login")
        box = page.locator("[name=email]").bounding_box()
        browser.close()
    x, y = box["x"] + 5, box["y"] + 5
    window.do({"type": "down", "x": x, "y": y}, {"type": "up", "x": x, "y": y})
    window.do(*({"type": "text", "text": c} for c in "me@"), {"type": "text", "text": "example.com"}, {"type": "key", "key": "Tab"})
    window.do({"type": "text", "text": "Mine#Pass1"}, {"type": "key", "key": "Enter"})
    window.until(lambda s: s["signed_in"])
    window.save()
    state = window.until(lambda s: s["state"] in ("saved", "failed"), 60)
    assert state["state"] == "saved", state["message"]

    db.rollback()
    [profile] = db.query(AuthProfile).filter_by(project_id=project_id).all()
    assert "password" not in decrypt_credentials(profile.encrypted_credentials)
    manager, project = AuthManager(db), db.get(Project, project_id)
    assert manager.authenticate_frontend(profile, project, allow_local=True).success
    manager.forget_session(profile)
    db.commit()
    gone = manager.authenticate_frontend(profile, project, allow_local=True)
    assert not gone.success and "live browser" in gone.message
    assert build_ai_safe_auth_summary("frontend", "form_login", None, has_password=False)["secret_references"] == []


def test_only_the_person_who_opened_it_can_use_it(client, db, site: Site, project_id: int) -> None:
    window = Window(client, project_id)
    login = live_login._open[window.now["id"]]
    project = db.get(Project, project_id)
    assert live_login.find(login.id, user_id=login.user_id + 1, project_id=project_id) is None
    assert live_login.find(login.id, user_id=login.user_id, project_id=project_id + 1) is None
    assert client.get(f"{window.path}/something-else").status_code == 404
    bad = client.post(f"{window.path}/{login.id}/events", json={"events": [{"type": "script", "text": "x"}]})
    assert bad.status_code == 422
    second = live_login.start(user_id=login.user_id, project=project, profile=None, allow_local=True)
    login._thread.join(30)
    assert login.state == "closed"  # one per person
    second.send({"type": "close"})
    second._thread.join(30)
    assert second.state == "closed" and second.picture == b""


def test_it_does_not_open_internal_addresses() -> None:
    login = live_login.LiveLogin.__new__(live_login.LiveLogin)
    login._hosts, login.allow_local, login._blocked = {}, False, False
    for bad in ("http://127.0.0.1:8000/", "http://169.254.169.254/latest", "ws://10.0.0.5/", "file:///c:/windows/win.ini"):
        assert login._is_public(bad) is False, bad
    assert login._is_public("data:image/png;base64,AA") is True


def test_a_redirect_into_the_internal_network_is_not_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    class Bad(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/":
                self.send_response(302)
                self.send_header("Location", f"http://localhost:{self.server.server_port}/secret")
                self.end_headers()
            else:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"<h1>secret</h1>")

        def log_message(self, *args) -> None: ...

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Bad)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    project = Project(id=1, name="x", base_url=f"http://127.0.0.1:{server.server_port}/", allowed_domains=["127.0.0.1", "localhost"])
    login = live_login.LiveLogin(user_id=1, project=project, profile=None, allow_local=True)
    monkeypatch.setattr(login, "_is_public", lambda url: "localhost" not in url)
    login._thread.start()
    login._thread.join(40)
    server.shutdown()
    assert login.state == "failed" and "internal network" in login.message and login.picture == b""


def test_a_run_is_filmed_and_the_film_is_deleted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "STORAGE_DIR", str(tmp_path))
    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(record_video_dir=str(tmp_path / "video"))
        page = context.new_page()
        assert live_view.film(page, test_case_id=1, title="t", steps=2) is None  # not part of a job
        with live_view.recording(77):
            film = live_view.film(page, test_case_id=5, title="Coupon works", steps=2, console=["Boom"],
                                  responses=[{"method": "GET", "url": "https://x.test/cart?token=abc", "status": 200, "resource_type": "document"}])
            page.wait_for_timeout(200)
            assert not live_view.live_view_path(77).exists()  # the empty window is no picture
            page.goto("data:text/html,<h1>One</h1>")
            page.wait_for_timeout(400)
            first = live_view.live_view_path(77).read_bytes()
            assert first[:2] == b"\xff\xd8" and not film.watched()
            film.step(1, "Click: #go")
            page.set_content("<h1 style='background:red'>Two</h1>")
            page.wait_for_timeout(400)
            assert live_view.read_picture(77) != first and film.watched()
            status = live_view.read_status(77)
            assert (status["test_case_id"], status["step"], status["steps"], status["label"]) == (5, 1, 2, "Click: #go")
            film.done(1, "passed")
            status = live_view.read_status(77)
            assert [(a["step"], a["status"]) for a in status["log"]] == [(1, "passed")] and status["console"] == ["Boom"]
            assert status["network"] == [{"method": "GET", "url": "https://x.test/cart", "status": 200, "kind": "document"}]
            # Many changes at once: the last one is what stays in view.
            page.evaluate("async () => { for (let i = 0; i < 30; i++) { document.body.style.background = i % 2 ? 'red' : 'blue'; await new Promise(requestAnimationFrame); } document.body.style.background = 'rgb(0,255,0)' }")
            film.done(2, "passed")
            page.wait_for_timeout(300)
            red, green, blue = Image.open(live_view.live_view_path(77)).convert("RGB").getpixel((600, 400))
            assert green > 200 and red < 60 and blue < 60
            film.finish()
            film.finish()  # once is enough, twice is no problem
            status = live_view.read_status(77)
            assert (status["phase"], status["label"], len(status["log"])) == ("ended", "Checking the result", 2)
            live_view.announce(6, "Menu opens", 3)
            status = live_view.read_status(77)
            assert (status["test_case_id"], status["phase"], status["step"]) == (6, "opening", 0)
            assert live_view.read_picture(77) is None  # never the picture of the test before
        assert live_view.read_picture(77) is None and live_view.read_status(77) is None
        context.close()
        assert next((tmp_path / "video").glob("*.webm")).stat().st_size > 0  # the evidence is recorded as before
        browser.close()


def test_the_backup_answers_when_the_first_ai_is_slow(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    class Main:
        _paused_until = 0.0
        api_key = "x"

        def __init__(self, **_) -> None: ...

        def _generate_with_gemini(self, *_) -> str:
            asked.append("main")
            time.sleep(1.5)
            return "late"

    class Backup:
        api_key = "x"

        def __init__(self, **_) -> None: ...

        def generate_json(self, *_) -> str:
            asked.append("backup")
            return "quick"

    monkeypatch.setattr(quick_answer, "GeminiClient", Main)
    monkeypatch.setattr(quick_answer, "OpenRouterClient", Backup)
    monkeypatch.setattr(quick_answer, "PATIENCE_S", 0.1)
    monkeypatch.setattr(quick_answer.QuickAI, "_slow_until", 0.0)
    assert quick_answer.QuickAI().generate_json("s", "u") == "quick" and asked == ["main", "backup"]
    assert quick_answer.QuickAI().generate_json("s", "u") == "quick" and asked == ["main", "backup", "backup"]

    monkeypatch.setattr(Backup, "generate_json", lambda *_: (_ for _ in ()).throw(RuntimeError("down")))
    assert quick_answer.QuickAI().generate_json("s", "u") == "late"  # the other one still counts
