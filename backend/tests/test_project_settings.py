"""Settings of a project: instructions, environments, device, how often to log in, file notes and the comment for GitHub."""
import json

import pytest

from app.config import settings
from app.database.session import SessionLocal
from app.models.auth_profile import AuthProfile
from app.models.execution import TestResult, TestRun
from app.models.job import BackgroundJob
from app.models.project import Project
from app.models.test_case import TestCase
from app.models.chat import ChatSession
from app.security.credential_vault import encrypt_credentials
from app.services import chat_agent as agent
from app.services.project_context import context_for_tests
from app.services.site_brief import site_data
from test_authenticated_workflow import _add_login, _server, db, project_id, site  # noqa: F401 - fixtures
from test_chat_flow import add_test, chat, end_job, ready_project  # noqa: F401 - chat is a fixture
from test_ci_runs import RUNS, end_run, github, make_key, with_key  # noqa: F401 - github is a fixture
from test_project_home import friend, url  # noqa: F401 - friend is a fixture

LIVE = {"name": "Live", "base_url": "https://www.shop.example.com/", "environment_type": "production"}


def patch(client, pid: int, **changes):
    return client.patch(f"/api/v1/projects/{pid}", json=changes)


def test_extra_instructions_reach_every_ai_without_passwords(chat) -> None:  # noqa: F811
    session = ready_project(chat)
    pid = session["project_id"]
    saved = patch(chat, pid, extra_instructions="  Test the queue first. password: hunter2!  ").json()["extra_instructions"]
    assert saved.startswith("Test the queue first.") and "hunter2" not in saved
    with SessionLocal() as db:  # noqa: F811
        project = db.get(Project, pid)
        for text in (
            context_for_tests(db, pid, upload_files=True), site_data(db, project), agent.project_data(db, db.get(ChatSession, session["id"])),
        ):
            assert "Test the queue first." in text and "hunter2" not in text
    assert "extra instructions" in " ".join(a["text"] for a in chat.get(url(pid, "activity")).json())
    assert patch(chat, pid, name="Shop").json()["extra_instructions"] == saved  # not touched
    assert patch(chat, pid, extra_instructions="").json()["extra_instructions"] is None
    assert patch(chat, pid, extra_instructions="x" * 4001).status_code == 422


def test_a_note_says_what_a_test_file_is(chat) -> None:  # noqa: F811
    pid = ready_project(chat)["project_id"]
    where = url(pid, "test-files")
    for name in ("a.png", "b.png"):
        chat.post(where, params={"name": name}, content=b"x")
    noted = chat.patch(where, params={"name": "a.png"}, json={"note": " A photo\nof a person "})
    assert noted.json()["note"] == "A photo of a person"
    assert [f["note"] for f in chat.get(url(pid, "overview")).json()["test_files"]] == ["A photo of a person", None]
    with SessionLocal() as db:  # noqa: F811
        assert "a.png (A photo of a person), b.png" in context_for_tests(db, pid, upload_files=True)
    assert chat.patch(where, params={"name": "../a.png"}, json={"note": "x"}).status_code == 404
    chat.delete(where, params={"name": "a.png"})
    chat.post(where, params={"name": "a.png"}, content=b"another")
    assert chat.get(url(pid, "overview")).json()["test_files"][0]["note"] is None


def test_the_device_is_used_for_runs_and_explorations(chat) -> None:  # noqa: F811
    session = ready_project(chat)
    pid = session["project_id"]
    assert patch(chat, pid, device="watch").status_code == 422
    assert patch(chat, pid, device="phone").json()["device"] == "phone"
    case = add_test(pid, status="approved")
    with SessionLocal() as db:  # noqa: F811
        row = db.get(TestCase, case)
        row.module_type, row.structured_definition = "frontend", {"start_url": "/", "steps": [{"action": "navigate", "url": "/"}, {"action": "assert_text", "text": "Tea"}]}
        db.commit()
    one, two = (
        chat.post(url(pid, "jobs/run-frontend"), json={"test_case_ids": [case], **more}).json()
        for more in ({}, {"viewport_width": 1000, "viewport_height": 700})
    )
    with SessionLocal() as db:  # noqa: F811
        assert "result_reference" in one, one
        sizes = [(r.viewport_width, r.viewport_height) for r in (db.get(TestRun, j["result_reference"]["run_id"]) for j in (one, two))]
    assert sizes == [(390, 844), (1000, 700)]


def test_another_environment_becomes_the_default_with_its_own_login(chat, friend, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(settings, "ALLOW_LOCAL_TARGETS", False)
    session = ready_project(chat)
    pid = session["project_id"]
    where = url(pid, "environments")
    with SessionLocal() as db:  # noqa: F811
        staging_login = _add_login(db, pid, "https://staging.shop.example.com").id
    made = chat.post(where, json=LIVE)
    assert made.status_code == 201, made.text
    default, live = made.json()
    assert (default["name"], default["is_default"], default["login"], live["login"]) == ("default", True, "password", None)
    assert live["allowed_domains"] == ["www.shop.example.com"] and "hunter" not in made.text and "Right#Pass1" not in made.text
    assert chat.post(where, json={**LIVE, "name": "DEFAULT"}).status_code == 409
    assert chat.post(where, json={**LIVE, "name": "Local", "base_url": "http://10.0.0.1/"}).status_code in (400, 422)
    assert friend.get(where).status_code == 403 and friend.post(f"{where}/{live['id']}/default").status_code == 403

    assert chat.post(f"{where}/{live['id']}/default").status_code == 409  # the exploration still runs
    end_job(session["jobs"][0]["id"], {"pages_discovered": 0})
    now = chat.post(f"{where}/{live['id']}/default")
    assert now.status_code == 200, now.text
    assert (now.json()["environment_name"], now.json()["environment_type"]) == ("Live", "production")
    assert now.json()["base_url"].startswith("https://www.shop.example.com") and now.json()["allowed_domains"] == ["www.shop.example.com"]
    listed = chat.get(where).json()
    assert [(e["name"], e["login"]) for e in listed] == [("Live", None), ("default", "password")]
    assert chat.get(url(pid, "overview")).json()["login"] is None and chat.get(url(pid, "overview")).json()["environments"] == 2
    with SessionLocal() as db:  # noqa: F811
        assert db.get(AuthProfile, staging_login).is_active is False
        db.add(AuthProfile(project_id=pid, name="By hand", module_type="frontend", auth_type="form_login", login_url="https://www.shop.example.com/login", encrypted_credentials=encrypt_credentials({})))
        db.commit()
    assert chat.get(where).json()[0]["login"] == "live"

    # A test that changes data is refused on the live site, also when it was approved on staging.
    risky = add_test(pid, "Deletes", status="approved", destructive=True)
    refused = chat.post(url(pid, "jobs/run-backend"), json={"test_case_ids": [risky], "confirm_destructive": True})
    assert refused.status_code in (400, 403, 409), refused.text

    back = chat.post(f"{where}/{listed[1]['id']}/default").json()
    assert (back["environment_name"], back["environment_type"]) == ("default", "staging")
    with SessionLocal() as db:  # noqa: F811
        assert db.get(AuthProfile, staging_login).is_active is True


def test_an_environment_is_changed_and_deleted_with_its_logins(chat) -> None:  # noqa: F811
    session = ready_project(chat)
    pid = session["project_id"]
    end_job(session["jobs"][0]["id"], {"pages_discovered": 0})
    where = url(pid, "environments")
    env = chat.post(where, json=LIVE).json()[1]["id"]
    chat.post(f"{where}/{env}/default")
    with SessionLocal() as db:  # noqa: F811
        login = _add_login(db, pid, "https://www.shop.example.com").id
    chat.post(f"{where}/{env}/default")  # and back again
    changed = chat.patch(f"{where}/{env}", json={**LIVE, "name": "Shop", "environment_type": "qa"}).json()[1]
    assert (changed["name"], changed["environment_type"], changed["login"]) == ("Shop", "qa", "password")
    assert patch(chat, pid, environment_name="shop").status_code == 409
    assert patch(chat, pid, environment_name="Staging").json()["environment_name"] == "Staging"
    other = ready_project(chat)["project_id"]
    assert chat.delete(f"{url(other, 'environments')}/{env}").status_code == 404
    assert chat.delete(f"{where}/{env}").status_code == 204
    assert [e["name"] for e in chat.get(where).json()] == ["Staging"]
    with SessionLocal() as db:  # noqa: F811
        assert db.get(AuthProfile, login) is None


@pytest.mark.parametrize(("once", "more_logins"), [(True, 0), (False, 2)])
def test_logging_in_once_or_for_every_test(client, db, site, project_id: int, once: bool, more_logins: int) -> None:  # noqa: F811
    site.accounts["user@example.com"] = "Right#Pass1"
    _add_login(db, project_id, site.url)
    assert patch(client, project_id, login_once_per_run=once).json()["login_once_per_run"] is once
    cases = [
        TestCase(
            project_id=project_id, module_type="frontend", title=title, description="x", category="navigation", severity="low",
            target_identifier=path, expected_result="Opens",
            structured_definition={"start_url": path, "session": who, "steps": [{"action": "navigate", "url": path}, {"action": "assert_url", "url": path}]},
        )
        for title, path, who in (("Orders", "/orders", "authenticated"), ("About", "/about", "anonymous"), ("Orders again", "/orders", "authenticated"))
    ]
    db.add_all(cases)
    db.commit()
    ids = [c.id for c in cases]
    client.post(f"/api/v1/projects/{project_id}/test-cases/batch-approve", json={"test_case_ids": ids})
    run = client.post(f"/api/v1/projects/{project_id}/frontend/runs", json={"test_case_ids": ids, "async_mode": False}).json()
    db.rollback()
    rows = db.query(TestResult).filter(TestResult.test_run_id == run["id"]).all()
    assert [r.status for r in rows] == ["passed"] * 3, [r.error_description for r in rows]
    assert site.logins == 1 + more_logins  # one at the start; a public test needs none
    assert run["environment_name"] == "default" and (run["viewport_width"], run["viewport_height"]) == (1920, 1080)


def test_the_comment_for_a_pull_request(chat, github) -> None:  # noqa: F811
    pid = ready_project(chat)["project_id"]
    assert chat.get(url(pid, "overview")).json()["github"] == "none"
    head = with_key(make_key(chat, pid))
    assert chat.get(url(pid, "overview")).json()["github"] == "key"
    case = add_test(pid, status="approved")
    [run_id] = github.post(RUNS, headers=head).json()["run_ids"]
    ask = {"ids": run_id, "format": "comment", "page": "https://tester.example.com"}
    assert "running: 0 of 1" in github.get(RUNS, params=ask, headers=head).json()["body"]
    end_run(run_id, case, "failed", 'Got "500" | not <201>')
    answer = github.get(RUNS, params=ask, headers=head)
    body = json.loads(answer.text)["body"]
    assert list(answer.json()) == ["body"] and "1 failed" in body and "<201>" not in body
    assert f"(https://tester.example.com/?project={pid}&tab=runs&run={run_id})" in body
    assert chat.get(url(pid, "overview")).json()["github"] == "connected"
    for bad in ("javascript:alert(1)", "https://x.com/) [y](https://z.com", "https://x.com/<b>"):
        assert github.get(RUNS, params={**ask, "page": bad}, headers=head).status_code == 422
    with SessionLocal() as db:  # noqa: F811
        assert db.query(BackgroundJob).filter_by(project_id=pid, job_type="backend_execution").count() == 1
