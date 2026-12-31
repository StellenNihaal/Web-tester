"""Keys for a GitHub Action, and the runs that are started with them (requires web_tester_test)."""
import pytest
from fastapi.testclient import TestClient

from app.database.session import SessionLocal
from app.main import app as application
from app.models.execution import TestResult, TestRun
from app.models.job import BackgroundJob
from app.models.project_extras import CiKey
from app.models.reporting import AuditLog
from test_chat_flow import add_test, chat, ready_project  # noqa: F401 - chat is a fixture
from test_project_home import friend, member_id, url  # noqa: F401 - friend is a fixture

RUNS = "/api/v1/ci/runs"


@pytest.fixture
def github():
    """A machine without a login."""
    with TestClient(application) as machine:
        yield machine


def with_key(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def make_key(client, project_id: int) -> str:
    made = client.post(url(project_id, "ci-keys"), json={"name": "Main"})
    assert made.status_code == 201, made.text
    return made.json()["key"]


def end_run(run_id: int, case: int, status: str, reason: str | None = None) -> None:
    with SessionLocal() as db:
        db.add(TestResult(test_run_id=run_id, test_case_id=case, status=status, error_description=reason))
        run = db.get(TestRun, run_id)
        run.status = "completed"
        for job in db.query(BackgroundJob).filter_by(project_id=run.project_id, job_type="backend_execution"):
            job.status = "completed"
        db.commit()


def test_the_key_is_shown_once_and_only_its_hash_is_kept(chat, friend) -> None:  # noqa: F811
    pid = ready_project(chat)["project_id"]
    key = make_key(chat, pid)
    [listed] = chat.get(url(pid, "ci-keys")).json()
    assert listed["hint"] == key[-4:] and listed["last_used_at"] is None and "key" not in listed and "key_hash" not in listed
    with SessionLocal() as db:
        row = db.get(CiKey, listed["id"])
        assert key not in (row.key_hash, row.name, row.hint) and len(row.key_hash) == 64
        [entry] = db.query(AuditLog).filter_by(project_id=pid, action="ci_key.created")
        assert key not in str(entry.metadata_json if hasattr(entry, "metadata_json") else vars(entry))
    for answer in (friend.get(url(pid, "ci-keys")), friend.post(url(pid, "ci-keys"), json={}), friend.delete(url(pid, f"ci-keys/{listed['id']}"))):
        assert answer.status_code == 403


def test_a_workflow_runs_the_approved_tests_and_reads_the_result(chat, github) -> None:  # noqa: F811
    pid = ready_project(chat)["project_id"]
    head = with_key(make_key(chat, pid))
    assert github.post(RUNS, headers=head).status_code == 409  # nothing is approved
    case = add_test(pid, status="approved")
    add_test(pid, "Pending")
    add_test(pid, "Deletes", status="approved", destructive=True)

    started = github.post(RUNS, headers=head)
    assert started.status_code == 202, started.text
    [run_id] = started.json()["run_ids"]
    assert github.post(RUNS, headers=head).json()["run_ids"] == [run_id]  # it already runs
    with SessionLocal() as db:
        [job] = db.query(BackgroundJob).filter_by(project_id=pid, job_type="backend_execution")
        assert job.test_case_ids == [case]
    assert github.get(RUNS, params={"ids": run_id}, headers=head).json()["status"] == "running"

    end_run(run_id, case, "failed", "Got 500 | not <201>")
    result = github.get(RUNS, params={"ids": run_id}, headers=head).json()
    assert (result["status"], result["passed"], result["failed"], result["total"]) == ("failed", 0, 1, 1)
    assert result["failures"][0]["title"] == "Order tea" and "0 of 1 tests passed" in result["summary"]
    assert "| Order tea | failed |" in result["summary"] and "<201>" not in result["summary"]
    assert chat.get(url(pid, "ci-keys")).json()[0]["last_used_at"]
    text = github.get(RUNS, params={"ids": run_id, "format": "text"}, headers=head).text
    assert text.split("\n")[0] == "failed" and text.split("\n", 1)[1] == result["summary"]
    again = github.post(RUNS, params={"format": "text"}, headers=head)
    assert again.status_code == 202 and again.text.isdigit() and int(again.text) > run_id


def test_all_passed_is_a_success_and_a_stopped_run_is_not(chat, github) -> None:  # noqa: F811
    pid = ready_project(chat)["project_id"]
    head = with_key(make_key(chat, pid))
    case = add_test(pid, status="approved")
    [run_id] = github.post(RUNS, headers=head).json()["run_ids"]
    end_run(run_id, case, "passed")
    assert github.get(RUNS, params={"ids": run_id}, headers=head).json()["status"] == "passed"
    with SessionLocal() as db:
        db.get(TestRun, run_id).status = "cancelled"
        db.commit()
    assert github.get(RUNS, params={"ids": run_id}, headers=head).json()["status"] == "failed"


def test_a_key_opens_only_its_own_project_and_nothing_else(chat, github) -> None:  # noqa: F811
    mine, other = ready_project(chat)["project_id"], ready_project(chat)["project_id"]
    head = with_key(make_key(chat, mine))
    add_test(other, status="approved")
    [run_id] = github.post(RUNS, headers=with_key(make_key(chat, other))).json()["run_ids"]
    assert github.get(RUNS, params={"ids": run_id}, headers=head).status_code == 404
    assert github.get(RUNS, params={"ids": "1;2"}, headers=head).status_code == 422
    assert github.get(url(mine, "overview"), headers=head).status_code == 401  # it is no login
    for bad in ({}, with_key("wt_wrong"), with_key(""), {"Authorization": "Basic abc"}):
        assert github.post(RUNS, headers=bad).status_code == 401


def test_a_deleted_key_and_a_user_without_access_start_nothing(chat, friend, github) -> None:  # noqa: F811
    pid = ready_project(chat)["project_id"]
    add_test(pid, status="approved")
    key = make_key(chat, pid)
    [listed] = chat.get(url(pid, "ci-keys")).json()
    assert chat.delete(url(pid, f"ci-keys/{listed['id']}")).status_code == 204
    assert github.post(RUNS, headers=with_key(key)).status_code == 401

    chat.post(url(pid, "members"), json={"email": "home-friend@example.com"})
    key = make_key(friend, pid)
    assert github.post(RUNS, headers=with_key(key)).status_code == 202
    chat.delete(url(pid, f"members/{member_id(chat, pid)}"))
    assert github.post(RUNS, headers=with_key(key)).status_code == 401


def test_a_project_has_only_so_many_keys(chat) -> None:  # noqa: F811
    pid = ready_project(chat)["project_id"]
    for _ in range(10):
        make_key(chat, pid)
    assert chat.post(url(pid, "ci-keys"), json={}).status_code == 409
