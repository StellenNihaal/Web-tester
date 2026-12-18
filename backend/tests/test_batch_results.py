"""The Execution page shows one entry per test batch, with the newest result of each test (requires web_tester_test)."""
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models.execution import TestResult, TestRun
from app.models.job import BackgroundJob
from app.models.test_case import TestCase
from app.security.access_control import SESSION_COOKIE_NAME, create_session_token
from app.models.user import User
from test_chunk11_6_case_mapping_isolation import db, env  # noqa: F401  (fixtures)

pytestmark = pytest.mark.usefixtures("require_test_database")


@pytest.fixture()
def api(db, env):
    client = TestClient(app)
    client.cookies.set(SESSION_COOKIE_NAME, create_session_token(db.get(User, env.owner_id)))
    return client


def _batch(db, env, count):
    job = BackgroundJob(project_id=env.project_id, user_id=env.owner_id, job_type="frontend_test_generation", status="completed")
    db.add(job)
    db.flush()
    cases = [
        TestCase(
            project_id=env.project_id, module_type="frontend", title=f"Test {job.id}-{n}", description="d",
            category="navigation", severity="medium", target_identifier="/", structured_definition={"steps": []},
            expected_result="ok", approval_status="approved", generation_job_id=job.id,
        )
        for n in range(3)
    ]
    db.add_all(cases)
    db.commit()
    return cases


def _run(db, env, *outcomes, status="completed"):
    run = TestRun(project_id=env.project_id, module_type="frontend", status=status, created_by=env.owner_id,
                  total_tests=len(outcomes))
    db.add(run)
    db.flush()
    db.add_all(TestResult(test_run_id=run.id, test_case_id=case.id, status=result) for case, result in outcomes)
    db.commit()
    return run


def test_each_batch_is_one_entry_and_a_new_result_replaces_the_old_one(db, env, api):
    first, second = _batch(db, env, 3), _batch(db, env, 3)
    _run(db, env, (first[0], "failed"))
    _run(db, env, (first[0], "passed"), (first[1], "error"))  # the same test again, and one more
    _run(db, env, (second[2], "passed"))
    cancelled = _run(db, env, (first[1], "skipped"), status="cancelled")  # never ran, so it changes nothing

    overview = api.get(f"/api/v1/projects/{env.project_id}/frontend/batch-results").json()
    assert [(b["number"], b["tested"], b["passed"], b["failed"], b["blocked"]) for b in overview] == [
        (2, 1, 1, 0, 0),
        (1, 2, 1, 0, 1),
    ]
    assert overview[1]["test_case_count"] == 3

    batch = api.get(f"/api/v1/projects/{env.project_id}/frontend/batch-results/1").json()
    assert [(r["test_case_id"], r["status"]) for r in batch["results"]] == [(first[0].id, "passed"), (first[1].id, "error")]
    assert cancelled.id not in {r["id"] for r in batch["runs"]}
    assert all(r["test_batch_numbers"] == [1] for r in batch["runs"])


def test_a_running_batch_says_so_and_an_unknown_one_is_not_found(db, env, api):
    cases = _batch(db, env, 3)
    running = _run(db, env, (cases[0], "passed"), status="running")
    (entry,) = api.get(f"/api/v1/projects/{env.project_id}/frontend/batch-results").json()
    assert entry["active_run_ids"] == [running.id]
    assert api.get(f"/api/v1/projects/{env.project_id}/frontend/batch-results/1").json()["active_run_ids"] == [running.id]
    assert api.get(f"/api/v1/projects/{env.project_id}/frontend/batch-results/9").status_code == 404


def test_another_projects_batches_stay_hidden(db, env, api):
    _run(db, env, (_batch(db, env, 3)[0], "passed"))
    assert api.get(f"/api/v1/projects/{env.other_project_id}/frontend/batch-results").json() == []
