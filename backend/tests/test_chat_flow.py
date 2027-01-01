"""Conversations from an address to explained failures, and schedules (requires web_tester_test)."""
import io
import json
import threading
import zipfile
from datetime import datetime

import pytest

import app.api.chat as chat_api
import app.api.code_analysis as code_api
import app.api.jobs as jobs_api
from app.config import settings
from app.database.session import SessionLocal
from app.models.chat import ChatSession, TestSchedule
from app.models.discovery import CrawlBatch, DiscoveredPage
from app.models.auth_profile import AuthProfile
from app.models.execution import TestResult, TestRun
from app.models.job import BackgroundJob
from app.models.test_case import TestCase
from app.models.user import User
from app.schemas.chat import AIVerdicts, ChatDecision
from app.services import chat_agent as agent
from app.services import failure_triage, live_view, test_schedules
from app.services.project_context import context_for_tests
from app.services.test_schedules import start_approved_tests
from app.services.requirement_documents import DocumentError, hide_passwords, read_document
from app.workers import jobs_worker
from test_code_analysis import FakeAI

CHAT = "/api/v1/chat/sessions"


@pytest.fixture
def chat(client, tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "STORAGE_DIR", str(tmp_path))
    monkeypatch.setattr(jobs_api, "publish", lambda *a, **k: None)
    monkeypatch.setattr(code_api, "publish", lambda *a, **k: None)
    monkeypatch.setattr(agent, "ai_is_configured", lambda: False)
    monkeypatch.setattr(agent, "_in_background", lambda work, *args: work(*args))
    made: list[int] = []

    def begin(text: str, **more) -> dict:
        answer = client.post(CHAT, json={"text": text, **more})
        assert answer.status_code == 201, answer.text
        made.append(answer.json()["id"])
        return answer.json()

    client.begin = begin
    yield client
    for session_id in made:
        found = client.get(f"{CHAT}/{session_id}")
        if found.status_code != 200:
            continue
        client.delete(f"{CHAT}/{session_id}")
        if found.json()["project_id"]:
            client.delete(f"/api/v1/projects/{found.json()['project_id']}")


def draft(session: dict, **changes) -> dict:
    return {**session["draft"], "environment_type": "staging", **changes}


def ready_project(chat, **changes) -> dict:
    session = chat.begin("Test https://staging.shop.example.com")
    made = chat.post(f"{CHAT}/{session['id']}/create-project", json=draft(session, **changes))
    assert made.status_code == 200, made.text
    return made.json()


def end_job(job_id: int, result: dict | None = None, *, error: str | None = None) -> None:
    """What the worker does when a job ends."""
    with SessionLocal() as db:
        job = db.get(BackgroundJob, job_id)
        job.status = "running"
        db.commit()
        if error:
            jobs_worker._mark_job_failed(db, job_id, RuntimeError(error))
        else:
            jobs_worker._mark_job_completed(db, job, {**(job.result_reference or {}), **(result or {})}, "Done")


def add_page(project_id: int) -> int:
    with SessionLocal() as db:
        batch = CrawlBatch(project_id=project_id, start_url="https://staging.shop.example.com", page_count=1)
        db.add(batch)
        db.flush()
        db.add(DiscoveredPage(
            project_id=project_id, crawl_batch_id=batch.id, url="https://staging.shop.example.com/", route_path="/", title="Shop",
            interactive_elements={}, navigation_links=[],
        ))
        db.commit()
        return batch.id


def add_test(project_id: int, title: str = "Order tea", *, destructive: bool = False, status: str = "pending") -> int:
    with SessionLocal() as db:
        case = TestCase(
            project_id=project_id, module_type="backend", title=title, description="Order it", category="functional", severity="high",
            target_identifier="POST /api/orders", is_destructive=destructive, expected_result="It is ordered", approval_status=status,
            approved_at=datetime(2026, 1, 1) if status == "approved" else None, version=1, created_by_ai=True,
            structured_definition={
                "test_case_id": "BE-001", "title": title, "description": "Order it", "category": "functional", "priority": "P1",
                "severity": "high", "request": {"method": "POST", "path": "/api/orders"},
                "assertions": {"expected_status_codes": [201]}, "expected_result": "It is ordered", "is_destructive": destructive,
            },
        )
        db.add(case)
        db.commit()
        return case.id


def finish_run(session: dict, statuses: dict[int, tuple[str, int]]) -> None:
    [job] = [j for j in session["jobs"] if j["job_type"].endswith("_execution")]
    with SessionLocal() as db:
        run = db.get(TestRun, job["result_reference"]["run_id"])
        for case_id, (status, code) in statuses.items():
            db.add(TestResult(test_run_id=run.id, test_case_id=case_id, status=status, http_status_code=code, error_description=f"got {code}"))
        run.status = "completed"
        run.passed_tests = sum(s == "passed" for s, _ in statuses.values())
        run.failed_tests = sum(s == "failed" for s, _ in statuses.values())
        db.commit()
    end_job(job["id"])


# --- The whole way -------------------------------------------------------------------------------

def test_from_an_address_to_explained_failures(chat) -> None:
    session = chat.begin("Please test https://staging.shop.example.com. Checkout matters most")
    assert session["waiting_for"] == "setup" and session["status"] == "waiting" and session["project_id"] is None
    assert session["draft"]["name"] == "Shop" and session["draft"]["environment_type"] == "staging"
    assert session["draft"]["focus"] == "Checkout matters most"  # without the "Test" that belonged to the address
    url = f"{CHAT}/{session['id']}"

    session = chat.post(f"{url}/create-project", json=draft(session)).json()
    project_id = session["project_id"]
    assert project_id and session["status"] == "working" and session["waiting_for"] is None
    [crawl] = session["jobs"]
    assert crawl["job_type"] == "website_crawl" and session["crawl_job_id"] == crawl["id"]

    # The worker goes on by itself: nobody has the page open.
    batch = add_page(project_id)
    end_job(crawl["id"], {"pages_discovered": 1, "crawl_batch_id": batch})
    with SessionLocal() as db:
        [writing] = db.query(BackgroundJob).filter_by(project_id=project_id, job_type="frontend_test_generation")
        assert writing.request_payload["cover_all_pages"] and writing.request_payload["crawl_batch_id"] == batch
        assert "Checkout" in writing.request_payload["focus"]
        writing_id = writing.id

    good, bad, unwanted = (add_test(project_id, t) for t in ("Order tea", "Order nothing", "Not needed"))
    end_job(writing_id, {"test_case_ids": [good, bad, unwanted]})
    session = chat.get(url).json()
    assert session["waiting_for"] == "plan" and session["proposed_ids"] == [good, bad, unwanted]
    assert session["messages"][-1]["card"] == {"type": "plan", "count": 3}
    assert "**What's covered**\n- **API: Functional** (high):\n  - Order tea: It is ordered" in session["messages"][-1]["text"]

    session = chat.post(f"{url}/plan", json={"test_case_ids": [good, bad]}).json()
    assert session["proposed_ids"] == [] and session["status"] == "working"
    with SessionLocal() as db:
        states = {c.id: c.approval_status for c in db.query(TestCase).filter_by(project_id=project_id)}
    assert states == {good: "approved", bad: "approved", unwanted: "pending"}

    finish_run(session, {good: ("passed", 201), bad: ("failed", 500)})
    session = chat.get(url).json()
    said, card = session["messages"][-1]["text"], session["messages"][-1]["card"]
    assert "**What did not work**" in said and "Order nothing" in said and "**What works**\n- Order tea" in said
    [steps] = [m["card"]["steps"] for m in session["messages"] if (m["card"] or {}).get("job_type") == "backend_execution"]
    assert steps == [{"text": "Order tea", "state": "ok"}, {"text": "Order nothing", "state": "wrong"}]
    assert (card["type"], card["total"], card["passed"], card["failed"]) == ("run", 2, 1, 1)
    assert session["failed_count"] == 1 and session["status"] == "idle"

    session = chat.post(f"{url}/failures").json()
    card = session["messages"][-1]["card"]
    assert session["failed_count"] == 0 and [(i["test_case_id"], i["verdict"]) for i in card["items"]] == [(bad, "app")]
    assert isinstance(card["items"][0]["places"], str)  # the page shows it as it is
    assert "Order nothing" in card["prompt"] and "Fix the application code" in card["prompt"]

    session = chat.post(f"{url}/messages", json={"text": "/rerun"}).json()
    assert session["waiting_for"] == "run" and session["ready_ids"] == [bad]  # it asks first
    session = chat.post(f"{url}/run").json()
    assert session["ready_ids"] == [] and session["activity"] == "Running 1 test"
    [again] = [j for j in session["jobs"] if j["status"] == "queued"]
    assert again["test_case_ids"] == [bad]


def test_the_end_of_a_job_is_told_once(chat) -> None:
    session = ready_project(chat)
    end_job(session["jobs"][0]["id"], error="The site is down")
    url = f"{CHAT}/{session['id']}"
    first, second = chat.get(url).json(), chat.get(url).json()
    assert sum("could not explore" in m["text"] for m in second["messages"]) == 1
    assert len(first["messages"]) == len(second["messages"]) and "The site is down" in second["messages"][-1]["text"]
    assert second["messages"][-1]["card"]["options"] == [{"label": "Try again", "text": "/explore"}]


# --- Approval and safety -------------------------------------------------------------------------

def test_changing_data_needs_a_confirmation_and_a_message_is_none(chat) -> None:
    session = ready_project(chat)
    url, project_id = f"{CHAT}/{session['id']}", session["project_id"]
    case = add_test(project_id, destructive=True)
    refused = chat.post(f"{url}/plan", json={"test_case_ids": [case]})
    assert refused.status_code == 409 and "change data" in refused.text
    assert chat.post(f"{url}/plan", json={"test_case_ids": [case], "run": False, "confirm_destructive": True}).status_code == 200
    said = chat.post(f"{url}/messages", json={"text": "/run"}).json()
    assert "would change data" in said["messages"][-1]["text"]
    with SessionLocal() as db:
        assert db.query(TestRun).filter_by(project_id=project_id).count() == 0


def test_a_run_from_a_message_waits_for_a_yes(chat) -> None:
    session = ready_project(chat)
    url = f"{CHAT}/{session['id']}"
    case = add_test(session["project_id"])
    assert chat.post(f"{url}/run").status_code == 409
    chat.post(f"{url}/plan", json={"test_case_ids": [case], "run": False})
    asked = chat.post(f"{url}/messages", json={"text": "/run"}).json()
    assert asked["ready_ids"] == [case] and not [j for j in asked["jobs"] if j["job_type"].endswith("_execution")]
    left = chat.delete(f"{url}/run").json()
    assert left["ready_ids"] == [] and "nothing runs" in left["messages"][-1]["text"]
    chat.post(f"{url}/messages", json={"text": "/run"})
    with SessionLocal() as db:  # rejected after the question
        db.get(TestCase, case).approval_status = "rejected"
        db.commit()
    refused = chat.post(f"{url}/messages", json={"text": "yes"}).json()
    assert refused["ready_ids"] == [] or refused["waiting_for"] != "run"
    with SessionLocal() as db:
        assert db.query(TestRun).filter_by(project_id=session["project_id"]).count() == 0
        db.get(TestCase, case).approval_status = "approved"
        db.commit()
    chat.post(f"{url}/messages", json={"text": "/run"})
    started = chat.post(f"{url}/messages", json={"text": "yes please"}).json()
    assert [j["test_case_ids"] for j in started["jobs"] if j["job_type"] == "backend_execution"] == [[case]]


def test_api_tests_sign_in_with_the_newest_api_login(chat) -> None:
    session = ready_project(chat)
    pid = session["project_id"]
    add_test(pid, status="approved")
    logins = []
    for name in ("Old", "New", "Switched off"):
        made = chat.post(f"/api/v1/projects/{pid}/auth-profiles/backend", json={"name": name, "credentials": {"auth_type": "bearer", "token": "token-4471"}})
        assert made.status_code == 201, made.text
        logins.append(made.json()["id"])
    with SessionLocal() as db:
        db.get(AuthProfile, logins[2]).is_active = False
        db.commit()
    url = f"{CHAT}/{session['id']}"
    chat.post(f"{url}/messages", json={"text": "/run"})
    said = chat.post(f"{url}/messages", json={"text": "yes"}).json()
    assert "token-4471" not in str(said)
    with SessionLocal() as db:
        [run] = db.query(TestRun).filter_by(project_id=pid).all()
        assert run.auth_profile_id == logins[1]
        run.status = "completed"
        for job in db.query(BackgroundJob).filter_by(project_id=pid, job_type="backend_execution"):
            job.status = "completed"
        db.commit()
        user = db.get(User, run.created_by)
        [scheduled] = start_approved_tests(db, pid, user)
        assert db.get(TestRun, scheduled).auth_profile_id == logins[1]


def test_tests_that_change_data_never_run_on_a_live_site(chat) -> None:
    session = ready_project(chat, environment_type="production")
    case = add_test(session["project_id"], destructive=True)
    answer = chat.post(f"{CHAT}/{session['id']}/plan", json={"test_case_ids": [case], "confirm_destructive": True})
    assert answer.status_code == 409 and "live site" in answer.text


def test_the_ai_cannot_start_a_test_by_itself(chat, monkeypatch: pytest.MonkeyPatch) -> None:
    session = ready_project(chat)
    add_test(session["project_id"])
    monkeypatch.setattr(agent, "ai_is_configured", lambda: True)
    ai = FakeAI(({"action": "run", "reply": "I start them."}))
    monkeypatch.setattr(agent, "GeminiClient", lambda: ai)
    monkeypatch.setattr(agent, "QuickAI", lambda: ai)
    said = chat.post(f"{CHAT}/{session['id']}/messages", json={"text": "run everything now"}).json()
    assert said["thinking"] is False and "Nothing starts before you say so" in said["messages"][-1]["text"]
    with SessionLocal() as db:
        assert db.query(TestRun).filter_by(project_id=session["project_id"]).count() == 0


def test_only_the_owner_sees_a_conversation(chat) -> None:
    session = chat.begin("https://staging.shop.example.com")
    with SessionLocal() as db:
        from app.models.user import User

        other = User(email="chat-other@example.com", hashed_password="x")
        db.add(other)
        db.commit()
        db.get(ChatSession, session["id"]).user_id = other.id
        db.commit()
        try:
            assert chat.get(f"{CHAT}/{session['id']}").status_code == 404
            assert session["id"] not in [s["id"] for s in chat.get(CHAT).json()]
        finally:
            db.delete(db.get(ChatSession, session["id"]))
            db.commit()
            db.delete(other)
            db.commit()


# --- Messages ------------------------------------------------------------------------------------

def test_a_message_can_add_tests_or_get_an_answer(chat, monkeypatch: pytest.MonkeyPatch) -> None:
    session = ready_project(chat)
    add_page(session["project_id"])
    monkeypatch.setattr(agent, "ai_is_configured", lambda: True)
    ai = FakeAI(({"action": "add_tests", "reply": "I will add that.", "focus": "expired coupon", "count": 3}))
    monkeypatch.setattr(agent, "GeminiClient", lambda: ai)
    monkeypatch.setattr(agent, "QuickAI", lambda: ai)
    url = f"{CHAT}/{session['id']}"
    said = chat.post(f"{url}/messages", json={"text": "also test an expired coupon, password: hunter2x"}).json()
    [job] = [j for j in said["jobs"] if j["job_type"] == "frontend_test_generation"]
    with SessionLocal() as db:
        payload = db.get(BackgroundJob, job["id"]).request_payload
    assert payload["focus"] == "expired coupon" and payload["max_cases"] == 3
    assert "hunter2x" not in json.dumps(said) and "hunter2x" not in "".join(ai.prompts)

    monkeypatch.setattr(agent, "QuickAI", lambda: FakeAI("no object"))
    said = chat.post(f"{url}/messages", json={"text": "why did it fail?"}).json()
    assert "No test failed" in said["messages"][-1]["text"]


def with_ai(monkeypatch: pytest.MonkeyPatch, *answers) -> FakeAI:
    ai = FakeAI(*answers)
    monkeypatch.setattr(agent, "ai_is_configured", lambda: True)
    monkeypatch.setattr(agent, "GeminiClient", lambda: ai)
    monkeypatch.setattr(agent, "QuickAI", lambda: ai)
    return ai


def test_an_empty_field_is_no_reason_to_lose_an_answer() -> None:
    given = {"action": "answer", "reply": "Three of four passed.", "suggestions": None, "focus": None, "module": None, "count": None}
    decision = ChatDecision.model_validate(given)
    assert (decision.reply, decision.module, decision.count, decision.suggestions) == ("Three of four passed.", "frontend", 5, [])
    assert [ChatDecision.model_validate({**given, "count": n}).count for n in (0, 99)] == [1, 15]
    verdict = {"result_id": 1, "verdict": "app", "cause": "Wrong total", "reason": "The total is wrong.", "fix": None}
    assert AIVerdicts.model_validate({"failures": [verdict]}).failures[0].fix == ""
    for needed in ("action", "reply"):  # these decide what happens
        with pytest.raises(ValueError):
            ChatDecision.model_validate({**given, needed: None})


def test_the_ai_talks_and_remembers_the_conversation(chat, monkeypatch: pytest.MonkeyPatch) -> None:
    session = ready_project(chat)
    url = f"{CHAT}/{session['id']}"
    ai = with_ai(monkeypatch, {"action": "answer", "reply": "Hello! **Checkout** matters most.", "suggestions": ["Test the checkout", 7, "x" * 200, "What is running?", "a", "b"]})
    said = chat.post(f"{url}/messages", json={"text": "hi, my favourite page is the basket"}).json()
    assert said["messages"][-1]["text"] == "Hello! **Checkout** matters most."
    assert [o["text"] for o in said["messages"][-1]["card"]["options"]] == ["Test the checkout", "What is running?", "a"]
    chat.post(f"{url}/messages", json={"text": "which page did I name?"})
    asked = ai.prompts[-1]
    assert "my favourite page is the basket" in asked and "Hello! **Checkout** matters most." in asked
    assert "website_crawl" in asked  # it can say what is going on


def test_the_chat_can_stop_jobs_and_an_answer(chat, monkeypatch: pytest.MonkeyPatch) -> None:
    session = ready_project(chat)
    url = f"{CHAT}/{session['id']}"
    said = chat.post(f"{url}/messages", json={"text": "stop"}).json()
    assert "You stopped this step" in said["messages"][-1]["text"] and said["status"] == "idle"
    assert "Nothing is running" in chat.post(f"{url}/messages", json={"text": "stop"}).json()["messages"][-1]["text"]

    # The answer comes after the user has stopped it: it is not used, and starts nothing.
    waiting: list = []
    monkeypatch.setattr(agent, "_in_background", lambda work, *args: waiting.append((work, args)))
    with_ai(monkeypatch, {"action": "explore", "reply": "Too late."})
    assert chat.post(f"{url}/messages", json={"text": "look again"}).json()["thinking"] is True
    [(work, args)] = waiting
    monkeypatch.setattr(agent, "project_data", lambda *a: chat.post(f"{url}/stop") and "{}")
    work(*args)
    said = chat.get(url).json()
    assert said["thinking"] is False and said["messages"][-1]["text"].startswith("I stopped") and said["status"] == "idle"


def test_before_there_is_a_project_the_chat_talks_and_corrects_the_proposal(chat, monkeypatch: pytest.MonkeyPatch) -> None:
    with_ai(monkeypatch, {"action": "answer", "reply": "Hi! Which website?"})
    session = chat.begin("hello")
    assert session["messages"][-1]["text"] == "Hi! Which website?" and session["draft"] is None
    url = f"{CHAT}/{session['id']}/messages"
    assert chat.post(url, json={"text": "shop.example.com"}).json()["draft"]["environment_type"] is None
    with_ai(monkeypatch, {"action": "change_draft", "reply": "Noted.", "environment_type": "qa", "name": "Tea"})
    said = chat.post(url, json={"text": "it is our qa site, call it Tea"}).json()
    assert (said["draft"]["environment_type"], said["draft"]["name"], said["draft"]["base_url"]) == ("qa", "Tea", "https://shop.example.com")
    assert said["project_id"] is None  # only the user's click creates it


@pytest.mark.parametrize("text, starts, says", [
    ("hello", 0, "Hello!"),
    ("how many tests are there?", 0, "0 tests"),
    ("blue elephants", 0, "Should I write tests for that?"),
    ("test a wrong password", 1, None),
    ("can you check the search?", 1, None),
])
def test_without_an_ai_only_a_clear_wish_starts_something(chat, text: str, starts: int, says: str | None) -> None:
    session = ready_project(chat)
    add_page(session["project_id"])
    said = chat.post(f"{CHAT}/{session['id']}/messages", json={"text": text}).json()
    assert len([j for j in said["jobs"] if j["job_type"] == "frontend_test_generation"]) == starts
    assert says is None or says in said["messages"][-1]["text"]


@pytest.mark.parametrize("text, address, environment", [
    ("test shop.example.com please", "https://shop.example.com", None),
    ("http://localhost:3000/app.", "http://localhost:3000/app", "staging"),
    ("see https://qa.shop.example.com/a?b=1, thanks", "https://qa.shop.example.com/a?b=1", "qa"),
    ("write to me@example.com about main.py", None, None),
])
def test_addresses(text: str, address: str | None, environment: str | None) -> None:
    assert agent.find_address(text) == address
    assert address is None or agent.guess_environment(address) == environment


def test_a_message_without_an_address_asks_for_one(chat) -> None:
    session = chat.begin("hello")
    assert session["draft"] is None and "address" in session["messages"][-1]["text"]
    session = chat.post(f"{CHAT}/{session['id']}/messages", json={"text": "www.shop.example.com"}).json()
    assert session["draft"]["base_url"] == "https://www.shop.example.com" and session["draft"]["environment_type"] is None


# --- Documents -----------------------------------------------------------------------------------

def word_file(text: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>')
    return buffer.getvalue()


def test_requirements_reach_the_test_writer(chat) -> None:
    session = ready_project(chat)
    url = f"{CHAT}/{session['id']}"
    added = chat.post(f"{url}/documents", params={"name": "prd.docx"}, content=word_file("A coupon expires after 30 days. Password: geheim99"))
    assert added.status_code == 201 and added.json()["documents"][0]["name"] == "prd.docx"
    batch = add_page(session["project_id"])
    end_job(session["jobs"][0]["id"], {"pages_discovered": 1, "crawl_batch_id": batch})
    with SessionLocal() as db:
        text = context_for_tests(db, session["project_id"], upload_files=True)
    assert "30 days" in text and "geheim99" not in text
    assert chat.post(f"{url}/documents", params={"name": "a.pdf"}, content=b"%PDF").status_code == 400


def test_documents_and_passwords() -> None:
    with pytest.raises(DocumentError):
        read_document("x.docx", b"no zip")
    with pytest.raises(DocumentError):
        read_document("x.docx", word_file("a").replace(b"PK", b"XX"))
    assert read_document("../a/b.md", b"# Rules")["name"] == "b.md"
    assert hide_passwords("test the password reset page")[1] is False
    assert hide_passwords("login a@b.co password hunter2")[0] == "login a@b.co password [hidden]"


# --- Failures ------------------------------------------------------------------------------------

def test_the_ai_gives_an_opinion_but_cannot_clear_a_proven_bug(chat, monkeypatch: pytest.MonkeyPatch) -> None:
    session = ready_project(chat)
    cases = [add_test(session["project_id"], f"T{n}", status="approved") for n in range(2)]
    with SessionLocal() as db:
        run = TestRun(project_id=session["project_id"], module_type="backend", status="completed", total_tests=2, created_by=1)
        db.add(run)
        db.flush()
        results = [TestResult(test_run_id=run.id, test_case_id=c, status="failed", http_status_code=code) for c, code in zip(cases, (500, 200))]
        db.add_all(results)
        db.commit()
        proven = type("Bug", (), {"id": 1, "confirmation": "HTTP 500", "details_json": {}})()
        first, second = failure_triage.failed_results(db, [run.id])
        monkeypatch.setattr(type(first), "bug_report", property(lambda self: proven if self.id == first.id else None))
        ai = FakeAI(({"failures": [
            {"result_id": r.id, "verdict": "test", "cause": "Wrong status expected", "reason": "The API is right.", "fix": "Expect 200"} for r in (first, second)
        ] + [{"result_id": 999999999, "verdict": "app", "cause": "made up", "reason": "made up"}]}))
        items, note = failure_triage.triage(db, [first, second], ai)
        monkeypatch.undo()
    assert note is None and [(i["verdict"], i["by_ai"]) for i in items] == [("app", False), ("test", True)]


# --- Schedules -----------------------------------------------------------------------------------

@pytest.mark.parametrize("fields, after, expected", [
    ({"frequency": "hourly", "minute": 15}, "2026-03-01 10:20", "2026-03-01 11:15"),
    ({"frequency": "daily", "hour": 9}, "2026-03-01 09:00", "2026-03-02 09:00"),
    ({"frequency": "daily", "hour": 9, "timezone": "Asia/Kolkata"}, "2026-03-01 00:00", "2026-03-01 03:30"),
    ({"frequency": "weekly", "hour": 9, "weekday": 0}, "2026-03-02 10:00", "2026-03-09 09:00"),
    ({"frequency": "monthly", "hour": 9, "day": 28}, "2026-02-28 09:00", "2026-03-28 09:00"),
    ({"frequency": "daily", "hour": 9, "timezone": "Europe/Berlin"}, "2026-03-28 09:00", "2026-03-29 07:00"),  # clocks change
])
def test_next_time(fields: dict, after: str, expected: str) -> None:
    schedule = TestSchedule(**{"minute": 0, "hour": 0, "weekday": 0, "day": 1, "timezone": "UTC", **fields})
    assert test_schedules.next_time(schedule, datetime.fromisoformat(after)) == datetime.fromisoformat(expected)


def test_a_schedule_runs_only_approved_tests_that_change_nothing(chat) -> None:
    session = ready_project(chat)
    pid = session["project_id"]
    made = chat.post(f"/api/v1/projects/{pid}/schedules", json={"name": "Nightly", "frequency": "daily", "hour": 2})
    assert made.status_code == 201, made.text
    sid = made.json()["id"]
    assert chat.post(f"/api/v1/projects/{pid}/schedules", json={"name": "x", "frequency": "daily", "timezone": "Mars/Base"}).status_code == 422
    assert "no approved test" in chat.post(f"/api/v1/schedules/{sid}/run").json()["last_note"]

    wanted = add_test(pid, status="approved")
    add_test(pid, "Pending")
    add_test(pid, "Deletes", status="approved", destructive=True)
    with SessionLocal() as db:
        db.get(TestSchedule, sid).next_run_at = datetime(2026, 1, 1)
        # Schedules of the user's own projects in this database must not start here.
        others = db.query(TestSchedule).filter(TestSchedule.id != sid, TestSchedule.is_active.is_(True), TestSchedule.next_run_at <= datetime(2026, 1, 2)).count()
        assert others == 0
        db.commit()
        assert test_schedules.run_due_schedules(db, datetime(2026, 1, 2)) == 1
        assert test_schedules.run_due_schedules(db, datetime(2026, 1, 2)) == 0
        [job] = db.query(BackgroundJob).filter_by(project_id=pid, job_type="backend_execution")
        assert job.test_case_ids == [wanted]
    [listed] = [s for s in chat.get("/api/v1/schedules").json() if s["id"] == sid]
    assert listed["last_run_ids"] and listed["last_note"] is None
    assert chat.delete(f"/api/v1/schedules/{sid}").status_code == 204


def test_live_picture(chat, monkeypatch) -> None:
    session = ready_project(chat)
    job_id = session["crawl_job_id"]
    address = f"/api/v1/chat/jobs/{job_id}/live-view"
    assert chat.get(address).status_code == 404
    live_view.show(type("Page", (), {"screenshot": lambda self, **k: b"jpeg"})(), live_view.prepare(job_id))
    seen = chat.get(address)
    assert seen.content == b"jpeg"

    # The film sends each picture once. The step waits until there is something new, or says that there is nothing.
    monkeypatch.setattr(chat_api, "LIVE_WAIT_S", 0.3)
    monkeypatch.setattr(chat_api, "LIVE_FILM_S", 0.8)
    later = threading.Timer(0.3, lambda: live_view._write(live_view.live_view_path(job_id), b"next one"))
    later.start()
    film = chat.get(f"/api/v1/chat/jobs/{job_id}/live-film")
    assert film.content == b'{"size": 4, "test_case_id": null}\njpeg{"size": 8, "test_case_id": null}\nnext one'
    step = f"/api/v1/chat/jobs/{job_id}/live-step"
    assert chat.get(step).json() is None and chat.get(step, params={"after": "0"}).json() is None
    with live_view.recording(job_id):
        live_view.announce(5, "Menu opens", 3)
        told = chat.get(step, params={"after": "0"}).json()
        assert (told["test_case_id"], told["phase"], told["steps"]) == (5, "opening", 3)
        assert chat.get(step, params={"after": told["version"]}).json() is None
