"""The project page: overview, documents, test files, GitHub, the brief, the activity log and sharing (requires web_tester_test)."""
import io
import json
import zipfile
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

import app.api.project_home as home
from app.automation.playwright_services import ActionExecutor, BlockedTestError
from app.database.base import utc_now
from app.database.session import SessionLocal
from app.main import app as application
from app.models.auth_profile import AuthProfile
from app.models.discovery import CrawlBatch, DiscoveredPage
from app.models.execution import TestResult, TestRun
from app.models.job import BackgroundJob
from app.models.project import Project
from app.models.project_extras import CiKey
from app.models.reporting import AuditLog
from app.models.test_case import TestCase
from app.security.access_control import SESSION_COOKIE_NAME
from app.services import chat_agent as agent
from app.services import github_source
from app.services.code_source import CodeSourceError, project_folder
from app.services.project_context import context_for_tests, save_brief
from app.services.test_files import clean_name, folder_of
from conftest import session_token
from test_chat_flow import CHAT, add_page, add_test, chat, end_job, ready_project  # noqa: F401 - chat is a fixture
from test_code_analysis import FakeAI


def url(project_id: int, path: str) -> str:
    return f"/api/v1/projects/{project_id}/{path}"


@pytest.fixture
def friend(chat):  # noqa: F811
    """Another user with an account."""
    with TestClient(application) as other:
        other.cookies.set(SESSION_COOKIE_NAME, session_token("home-friend@example.com"))
        yield other


def member_id(chat, project_id: int) -> int:  # noqa: F811
    return next(m["user_id"] for m in chat.get(url(project_id, "members")).json() if not m["is_owner"])


# --- Overview ------------------------------------------------------------------------------------


def test_the_overview_follows_the_project(chat) -> None:  # noqa: F811
    session = ready_project(chat)
    pid = session["project_id"]
    empty = chat.get(url(pid, "overview")).json()
    assert (empty["pages"], empty["tests"], empty["runs"], empty["last_results"], empty["login"]) == (0, 0, 0, None, None)
    assert empty["may_share"] is True and empty["outputs"] == []
    batch = add_page(pid)
    end_job(session["jobs"][0]["id"], {"pages_discovered": 1, "crawl_batch_id": batch})
    now = chat.get(url(pid, "overview")).json()
    assert now["pages"] == 1 and now["crawl_job_id"] == session["jobs"][0]["id"]
    assert chat.get(url(999_999_999, "overview")).status_code == 404


def test_every_test_comes_with_its_newest_result(chat, friend) -> None:  # noqa: F811
    pid = ready_project(chat)["project_id"]
    with SessionLocal() as db:
        cases = [
            TestCase(
                project_id=pid, module_type="frontend", title=title, description="x", category="search", severity="low",
                target_identifier="/", structured_definition={}, expected_result="x", approval_status="approved",
            )
            for title in ("Ran twice", "Ran once", "Never ran")
        ]
        owner = db.get(Project, pid).owner_id
        runs = [TestRun(project_id=pid, module_type="frontend", status="completed", created_by=owner) for _ in range(2)]
        db.add_all([*cases, *runs])
        db.flush()
        twice, once, _ = (c.id for c in cases)
        first, second = (r.id for r in runs)
        for run, case, status in ((first, twice, "failed"), (first, once, "error"), (second, twice, "passed")):
            db.add(TestResult(
                test_run_id=run, test_case_id=case, status=status,
                response_snapshot={"error_code": "authentication_required"} if status == "error" else None,
            ))
            db.flush()
        db.commit()
    found = {r["test_case_id"]: (r["run_id"], r["status"]) for r in chat.get(url(pid, "latest-results")).json()}
    assert found == {twice: (second, "passed"), once: (first, "error")}
    more = {r["test_case_id"]: (r["cause"], r["at_login"], r["change"]) for r in chat.get(url(pid, "latest-results")).json()}
    assert more == {twice: (None, False, "recovered"), once: ("The login did not work", True, None)}
    assert chat.get(url(pid, "overview")).json()["latest"] == {"passed": 1, "failed": 0, "blocked": 1}
    assert friend.get(url(pid, "latest-results")).status_code == 403

    # The list of all projects shows the same numbers.
    facts = {f["project_id"]: f for f in chat.get("/api/v1/projects/list-facts").json()}[pid]
    assert facts["latest"] == {"passed": 1, "failed": 0, "blocked": 1}
    assert (facts["has_api"], facts["github_action"], facts["is_shared"], facts["may_delete"]) == (False, False, False, True)
    assert facts["last_activity"] and facts["creator"] and "@" not in facts["creator"]
    assert pid not in [f["project_id"] for f in friend.get("/api/v1/projects/list-facts").json()]


def test_the_list_of_projects_tells_what_is_shared_and_connected(chat, friend) -> None:  # noqa: F811
    pid = ready_project(chat)["project_id"]
    friend.get("/api/v1/auth/me")
    assert chat.post(url(pid, "members"), json={"email": "home-friend@example.com"}).status_code == 201
    assert chat.patch(f"/api/v1/projects/{pid}", json={"swagger_url": "https://staging.shop.example.com/openapi.json"}).status_code == 200
    with SessionLocal() as db:
        db.add(CiKey(project_id=pid, created_by=db.get(Project, pid).owner_id, name="GitHub", key_hash="list-facts-test".ljust(64, "0"), hint="0000"))
        db.commit()
    facts = {f["project_id"]: f for f in friend.get("/api/v1/projects/list-facts").json()}[pid]
    assert (facts["has_api"], facts["github_action"], facts["is_shared"], facts["may_delete"]) == (True, True, True, False)
    assert facts["latest"] == {"passed": 0, "failed": 0, "blocked": 0}


def test_the_login_state_comes_from_the_last_exploration(chat) -> None:  # noqa: F811
    session = ready_project(chat)
    pid = session["project_id"]
    with SessionLocal() as db:
        profile = AuthProfile(
            project_id=pid, name="Test account", module_type="frontend", auth_type="form_login",
            login_url="https://staging.shop.example.com/login", encrypted_credentials="x",
        )
        db.add(profile)
        db.commit()
        profile_id = profile.id

    def state() -> dict:
        return chat.get(url(pid, "overview")).json()["login"]

    assert state()["state"] == "unknown"
    end_job(session["jobs"][0]["id"], {
        "pages_discovered": 0, "authentication": {"status": "login_failed", "message": "Wrong password", "auth_profile_id": profile_id},
    })
    assert (state()["state"], state()["message"]) == ("failed", "Wrong password")
    assert "encrypted" not in json.dumps(state())
    with SessionLocal() as db:  # logged in again since
        saved = db.get(AuthProfile, profile_id)
        saved.storage_state_path, saved.updated_at = "state.json", utc_now() + timedelta(seconds=5)
        db.commit()
    assert state()["state"] == "ok"


# --- Documents and the brief ---------------------------------------------------------------------


def test_documents_belong_to_the_project(chat) -> None:  # noqa: F811
    waiting = chat.begin("https://staging.shop.example.com")
    chat.post(f"{CHAT}/{waiting['id']}/documents", params={"name": "early.md"}, content=b"Orders over 50 ship free.")
    made = chat.post(f"{CHAT}/{waiting['id']}/create-project", json={**waiting["draft"], "environment_type": "staging"}).json()
    pid = made["project_id"]
    assert [d["name"] for d in made["documents"]] == ["early.md"]

    added = chat.post(url(pid, "documents"), params={"name": "prd.md"}, content=b"A coupon expires after 30 days. Password: geheim99")
    assert added.status_code == 201
    chat.post(url(pid, "documents"), params={"name": "prd.md"}, content=b"A coupon expires after 40 days. Password: geheim99")
    documents = chat.get(url(pid, "overview")).json()["documents"]
    assert [d["name"] for d in documents] == ["early.md", "prd.md"]
    text = chat.get(url(pid, f"documents/{documents[1]['id']}")).json()["text"]
    assert "40 days" in text and "geheim99" not in text
    with SessionLocal() as db:
        known = context_for_tests(db, pid, upload_files=True)
    assert "40 days" in known and "ship free" in known and "TEST_FILES" not in known and "BRIEF" not in known
    # Every conversation about the project sees them.
    assert [d["name"] for d in chat.begin("/help", project_id=pid)["documents"]] == ["early.md", "prd.md"]
    assert chat.post(url(pid, "documents"), params={"name": "a.pdf"}, content=b"%PDF").status_code == 400
    assert chat.delete(url(pid, f"documents/{documents[0]['id']}")).status_code == 204
    other = ready_project(chat)["project_id"]
    assert chat.get(url(other, f"documents/{documents[1]['id']}")).status_code == 404


BRIEF = {
    "purpose": "A shop for tea and mugs.", "users": ["Visitors who buy tea"],
    "flows": [{"name": "Pay with a coupon", "why": "The customer pays too much"}], "risks": [], "open_questions": ["Which coupons are valid?"],
}


def test_setup_explores_first_and_then_writes_the_brief(chat, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(agent, "ai_is_configured", lambda: True)
    ai = FakeAI(BRIEF)
    monkeypatch.setattr(agent, "GeminiClient", lambda: ai)
    pid = ready_project(chat)["project_id"]
    with SessionLocal() as db:
        db.query(BackgroundJob).filter_by(project_id=pid).update({"status": "cancelled"})
        db.commit()
    session = chat.begin("/setup", project_id=pid)
    assert session["title"] == "Learn the website"
    [job] = session["jobs"]
    assert job["job_type"] == "website_crawl"
    end_job(job["id"], {"pages_discovered": 1, "crawl_batch_id": add_page(pid)})
    after = chat.get(f"{CHAT}/{session['id']}").json()
    assert after["thinking"] is False and "A shop for tea and mugs." in after["messages"][-1]["text"]
    assert after["messages"][-1]["card"]["options"] == [{"label": "Plan the Tests", "text": "/plan"}]
    with SessionLocal() as db:  # only the brief was asked for
        assert db.query(BackgroundJob).filter_by(project_id=pid, job_type="frontend_test_generation").count() == 0
        assert "The customer pays too much" in context_for_tests(db, pid, upload_files=False)
    seen = chat.get(url(pid, "overview")).json()
    assert [o["kind"] for o in seen["outputs"]] == ["brief"] and seen["documents"][0]["kind"] == "brief"
    chat.post(f"{CHAT}/{session['id']}/messages", json={"text": "/setup"})  # written again, not twice
    assert len(chat.get(url(pid, "overview")).json()["documents"]) == 1


def test_a_brief_that_cannot_be_used_is_not_saved(chat, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    pid = ready_project(chat)["project_id"]
    add_page(pid)
    assert "takes an AI" in chat.begin("/setup", project_id=pid)["messages"][-1]["text"]
    monkeypatch.setattr(agent, "ai_is_configured", lambda: True)
    monkeypatch.setattr(agent, "GeminiClient", lambda: FakeAI({"purpose": ""}))
    answer = chat.begin("/setup", project_id=pid)["messages"][-1]
    assert "could not be used" in answer["text"] and answer["card"]["options"][0]["text"] == "/setup"
    assert chat.get(url(pid, "overview")).json()["documents"] == []


# --- Conversation without a text -----------------------------------------------------------------


def test_a_plan_can_be_applied_in_an_empty_conversation(chat) -> None:  # noqa: F811
    pid = ready_project(chat)["project_id"]
    assert chat.post(CHAT, json={}).status_code == 422
    session = chat.post(CHAT, json={"project_id": pid}).json()
    assert session["messages"] == [] and session["title"] == "New session"
    with SessionLocal() as db:
        case = TestCase(
            project_id=pid, module_type="frontend", title="[FE-1] Search works", description="Finds tea", category="search", severity="high", target_identifier="/",
            structured_definition={"steps": [{"action": "navigate", "url": "/"}]}, expected_result="ok", approval_status="pending",
        )
        db.add(case)
        db.commit()
        case_id = case.id
    done = chat.post(f"{CHAT}/{session['id']}/plan", json={"test_case_ids": [case_id], "run": True}).json()
    assert done["title"] == "Run the tests" and done["jobs"][0]["job_type"] == "frontend_execution"
    texts = [a["text"] for a in chat.get(url(pid, "activity")).json()]
    assert texts[:2] == ["started website tests", "approved a test"]
    chat.delete(f"{CHAT}/{session['id']}")


# --- Test files ----------------------------------------------------------------------------------


def test_a_test_uploads_only_files_of_its_project(chat, tmp_path) -> None:  # noqa: F811
    pid = ready_project(chat)["project_id"]
    added = chat.post(url(pid, "test-files"), params={"name": "..\\..\\my photo.png"}, content=b"picture")
    assert added.status_code == 201 and added.json() == {"name": "my photo.png", "size_bytes": 7, "note": None}
    assert (folder_of(pid) / "my photo.png").read_bytes() == b"picture"
    assert chat.post(url(pid, "test-files"), params={"name": "empty.txt"}, content=b"").status_code == 400
    with SessionLocal() as db:
        assert "my photo.png" in context_for_tests(db, pid, upload_files=True)
        assert context_for_tests(db, pid, upload_files=False) == ""
    secret = tmp_path / "secret.env"
    secret.write_text("KEY=1")
    for name in (str(secret), "../secret.env", "other.png", ""):
        with pytest.raises(BlockedTestError, match="not one of the project's test files"):
            ActionExecutor.upload_file(SimpleNamespace(), {"file_path": name}, {"project_id": pid})
    assert chat.delete(url(pid, "test-files"), params={"name": "../my photo.png"}).status_code == 404
    assert chat.delete(url(pid, "test-files"), params={"name": "my photo.png"}).status_code == 204
    chat.post(url(pid, "test-files"), params={"name": "left.txt"}, content=b"x")
    folder = folder_of(pid)
    chat.delete(f"/api/v1/projects/{pid}")
    assert not folder.exists()


def test_file_names() -> None:
    assert clean_name("a/b\\c:d?.txt") == "c_d_.txt"
    assert len(clean_name("x" * 300 + ".png")) <= 91
    for bad in ("", "..", "con.txt", "/"):
        with pytest.raises(ValueError):
            clean_name(bad)


# --- GitHub --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("address", "parts"),
    [
        ("github.com/you/app", ("you", "app", "HEAD")),
        ("https://github.com/you/my.app.git", ("you", "my.app", "HEAD")),
        ("https://www.github.com/you/app/tree/feature/x?tab=readme", ("you", "app", "feature/x")),
        ("https://github.com/you/app/", ("you", "app", "HEAD")),
    ],
)
def test_github_addresses(address: str, parts: tuple[str, str, str]) -> None:
    assert github_source.parse_address(address) == parts


@pytest.mark.parametrize(
    "address",
    ["https://evil.example.com/you/app", "https://github.com.evil.example.com/you/app", "https://github.com@evil.example.com/a/b",
     "http://127.0.0.1/github.com/a/b", "github.com/you", "https://github.com/you/..", "https://github.com/you/app/tree/../../x"],
)
def test_other_addresses_are_refused(address: str) -> None:
    with pytest.raises(CodeSourceError):
        github_source.parse_address(address)


def zip_bytes() -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("app-main/main.py", "print(1)")
    return data.getvalue()


def test_a_public_repository_is_fetched_like_an_upload(chat, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    pid = ready_project(chat)["project_id"]
    asked: list[httpx.Request] = []
    answers = {"/you/app/zip/HEAD": httpx.Response(200, content=zip_bytes()), "/you/moved/zip/HEAD": httpx.Response(302, headers={"location": "http://127.0.0.1/"}),
               "/you/html/zip/HEAD": httpx.Response(200, content=b"<html>")}

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return answers.get(request.url.path, httpx.Response(404))

    real = github_source.download
    monkeypatch.setattr(home, "download", lambda address, path: real(address, path, transport=httpx.MockTransport(answer)))
    got = chat.post(url(pid, "code/github"), json={"address": "github.com/you/app"})
    assert got.status_code == 201 and got.json()["source_name"] == "you/app"
    started = chat.post(url(pid, "jobs/code-analysis"), json={"upload_id": got.json()["upload_id"], "source_name": "you/app"})
    assert started.status_code == 202, started.text
    for name, words in (("private", "private or does not exist"), ("moved", "status 302"), ("html", "did not send a ZIP")):
        refused = chat.post(url(pid, "code/github"), json={"address": f"github.com/you/{name}"})
        assert refused.status_code == 400 and words in refused.text
    assert {r.url.host for r in asked} == {"codeload.github.com"}
    assert len(list(project_folder(pid).glob("upload-*.zip"))) == 1  # nothing is left of the refused ones
    monkeypatch.setattr(github_source, "MAX_UPLOAD_BYTES", 10)
    assert "larger" in chat.post(url(pid, "code/github"), json={"address": "github.com/you/app"}).text


# --- Activity ------------------------------------------------------------------------------------


def test_the_activity_log_says_who_did_what(chat) -> None:  # noqa: F811
    pid = ready_project(chat)["project_id"]
    with SessionLocal() as db:
        for n in range(3):
            db.add(AuditLog(user_id=None, project_id=pid, action="test_case.batch_approved", entity_type="test_case", entity_id=n + 1))
        db.commit()
    chat.post(url(pid, "documents"), params={"name": "prd.md"}, content=b"Coupons expire.")
    log = chat.get(url(pid, "activity")).json()
    assert [a["text"] for a in log] == ["added the document prd.md", "approved 3 tests", "started exploring the website", "created the project"]
    assert log[1]["who"] == "WebTester" and log[0]["who"] != "WebTester"
    older = chat.get(url(pid, "activity"), params={"before_id": log[1]["id"], "limit": 1}).json()
    assert [a["text"] for a in older] == ["started exploring the website"]


# --- Exploration notes ---------------------------------------------------------------------------


def test_exploration_notes_explain_what_was_found(chat) -> None:
    pid = ready_project(chat)["project_id"]
    assert chat.get(url(pid, "exploration-notes")).json() is None
    site = "https://staging.shop.example.com"
    field = {"type": "email", "name": "email", "label": "Your *email*", "required": True}
    with SessionLocal() as db:
        batch = CrawlBatch(project_id=pid, start_url=site, page_count=2)
        db.add(batch)
        db.flush()
        for path, status, category, seen in (
            ("/login", 200, "authentication", {
                "original_url": f"{site}/", "forms": [{"fields": [{"type": "hidden", "name": "_token"}, field], "submit_controls": [{"text": "Sign In"}]}],
                "network_errors": {"target_errors": [{"url": f"{site}/app.css?v=1", "status": 404}]},
                "console_errors": ["Failed to load resource: 404", "x is not defined"],
            }),
            ("/auth/google", 500, "error", {"parent_page": f"{site}/login", "buttons": [{"text": "", "near_text": "AuthController->redirect() at line 5"}]}),
        ):
            db.add(DiscoveredPage(
                project_id=pid, crawl_batch_id=batch.id, url=f"{site}{path}", route_path=path, title="Shop", http_status=status, category=category,
                interactive_elements=seen, navigation_links=[f"{site}/auth/google"] if status == 200 else [],
            ))
        save_brief(db, pid, "A tea shop.\n\nWhat must work\n- Pay: money\n- Log in")
        db.commit()
    notes = chat.get(url(pid, "exploration-notes")).json()
    parts = {s["title"]: s for s in notes["sections"]}
    assert notes["has_explanation"] and parts["What this app is"] == {"title": "What this app is", "items": ["A tea shop."], "by_ai": True}
    assert parts["What must work"]["items"] == ["Pay: money", "Log in"] and not parts["App overview"]["by_ai"]
    assert "Opening `/` sends you on to `/login`" in " ".join(parts["App overview"]["items"])
    assert parts["Sign-in"]["items"][0] == "`/login`: Your email (required) → “Sign In”"
    assert "Leads to `/auth/google`" in parts["Page by page"]["items"][0]
    wrong = " ".join(parts["Possible problems"]["items"])
    assert "`/auth/google` answers with a server error (500). The link to it is on `/login`" in wrong and "`AuthController->redirect()`" in wrong
    assert "style file `/app.css` does not load (404)" in wrong and "x is not defined" in wrong and "Failed to load" not in wrong


def test_the_history_of_one_test(chat, friend) -> None:  # noqa: F811
    pid = ready_project(chat)["project_id"]
    case = add_test(pid, status="approved")
    with SessionLocal() as db:
        for status in ("failed", "passed"):
            run = TestRun(project_id=pid, module_type="backend", status="completed", total_tests=1, created_by=db.get(Project, pid).owner_id)
            db.add(run)
            db.flush()
            db.add(TestResult(test_run_id=run.id, test_case_id=case, status=status))
        db.commit()
    assert [r["status"] for r in chat.get(url(pid, f"test-cases/{case}/results")).json()] == ["passed", "failed"]
    assert friend.get(url(pid, f"test-cases/{case}/results")).status_code == 403


# --- Sharing -------------------------------------------------------------------------------------


def test_a_shared_project_can_be_used_but_not_deleted_or_shared(chat, friend) -> None:  # noqa: F811
    pid = ready_project(chat)["project_id"]
    project = f"/api/v1/projects/{pid}"
    assert friend.get(project).status_code == 403 and pid not in [p["id"] for p in friend.get("/api/v1/projects").json()]
    assert chat.post(url(pid, "members"), json={"email": "nobody-here@example.com"}).status_code == 404
    assert chat.post(url(pid, "members"), json={"email": " Home-Friend@example.com "}).status_code == 201
    assert chat.post(url(pid, "members"), json={"email": "home-friend@example.com"}).status_code == 409

    assert friend.get(project).status_code == 200 and pid in [p["id"] for p in friend.get("/api/v1/projects").json()]
    assert friend.get(url(pid, "overview")).json()["may_share"] is False
    assert friend.get(url(pid, "test-cases")).status_code == 200
    made = friend.post(url(pid, "schedules"), json={"name": "Nightly", "frequency": "daily"})
    assert made.status_code == 201 and made.json()["id"] in [s["id"] for s in friend.get("/api/v1/schedules").json()]
    # Conversations stay private.
    assert friend.get(CHAT, params={"project_id": pid}).json() == []
    assert friend.delete(project).status_code == 403
    assert friend.post(url(pid, "members"), json={"email": "home-friend@example.com"}).status_code == 403
    owner_id = next(m["user_id"] for m in friend.get(url(pid, "members")).json() if m["is_owner"])
    assert friend.delete(url(pid, f"members/{owner_id}")).status_code == 403

    assert chat.delete(url(pid, f"members/{member_id(chat, pid)}")).status_code == 204
    assert friend.get(project).status_code == 403 and friend.get("/api/v1/schedules").json() == []


def test_a_member_can_leave(chat, friend) -> None:  # noqa: F811
    pid = ready_project(chat)["project_id"]
    chat.post(url(pid, "members"), json={"email": "home-friend@example.com"})
    assert friend.delete(url(pid, f"members/{member_id(chat, pid)}")).status_code == 204
    assert friend.get(f"/api/v1/projects/{pid}").status_code == 403
