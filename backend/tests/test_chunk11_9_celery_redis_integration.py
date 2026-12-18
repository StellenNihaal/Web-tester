"""Background jobs through the real pipeline: API process -> Redis -> Celery worker process -> MySQL.

Requires web_tester_test and a redis-server program. Every test here is live (see real_pipeline.py): jobs are
queued over HTTP or by the capability dispatcher, travel through Redis, and are executed by a separately
running worker with real HTTP requests or headless Chromium against a local website. Nothing is mocked, and no
worker function is called from this process.

Two waiting times are shortened by changing the stored timestamp instead of the setting, because other
processes may use the same database: the stale-job timeout (2 minutes) and Redis redelivery (1 hour).
"""

import json
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import httpx
import pytest

from app.database.base import utc_now
from app.database.session import SessionLocal
from app.models.execution import TestResult, TestRun
from app.models.job import BackgroundJob
from app.models.project import Project
from app.models.reporting import AuditLog, BugReport
from app.models.test_case import TestCase
from app.models.user import User
from app.security.access_control import SESSION_COOKIE_NAME, create_session_token
from app.testing_library import UnifiedTestPlan
from app.testing_library.execution_dispatcher import CapabilityExecutionDispatchRequest
from real_pipeline import BACKEND_DIR, Pipeline, find_redis_server, wait_for
from test_chunk11_6_case_mapping_isolation import PLAN_ID, db, env, item  # noqa: F401  (db and env are fixtures)
from test_chunk11_7_saved_browser_scenarios import case, save, shows, step
from test_chunk11_8_saved_api_scenarios import api, call

REDIS_SERVER = find_redis_server()

pytestmark = [
    pytest.mark.usefixtures("require_test_database"),
    pytest.mark.skipif(REDIS_SERVER is None, reason="redis-server was not found (set WEBTESTER_REDIS_SERVER)"),
]

TERMINAL = ("completed", "failed", "cancelled")
TASK = {"backend": "workers.run_backend_tests_job", "frontend": "workers.run_frontend_tests_job"}


@pytest.fixture(scope="module")
def running(require_test_database, tmp_path_factory):
    pipeline = Pipeline(tmp_path_factory.mktemp("pipeline"), REDIS_SERVER)
    try:
        pipeline.start()
        yield pipeline
    finally:
        pipeline.stop()


@pytest.fixture()
def pipeline(running):
    """An empty queue and no worker; each test starts the workers it needs."""
    yield running
    running.stop_workers()
    if not running.redis_running:
        running.start_redis()
    running.redis.flushall()


@pytest.fixture()
def site(db, env):
    """Local website and API. `/hold/...` answers only after site.gate is set, which keeps a job running."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/favicon.ico":
                return self._send(404)
            self.server.visited.append(self.path)
            if self.path.startswith("/hold"):
                self.server.gate.wait(40)
            return self._send(404 if self.path.startswith("/missing") else 200)

        def _send(self, status):
            page = "text/html" in (self.headers.get("Accept") or "")
            html = "<html><head><title>Site</title></head><body><h1>Welcome</h1></body></html>"
            body = (html if page else '{"ok": true}').encode()
            try:
                self.send_response(status)
                self.send_header("Content-Type", "text/html" if page else "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass  # the worker was killed while it waited

        def log_message(self, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server.visited, server.gate = [], threading.Event()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.base = f"http://127.0.0.1:{server.server_address[1]}"
    project = db.get(Project, env.project_id)
    project.base_url = project.api_base_url = server.base
    db.commit()
    yield server
    server.gate.set()
    server.shutdown()
    server.server_close()


@pytest.fixture()
def http(db, env, running):
    """HTTP client of the API process, signed in as the owner of the project."""
    token = create_session_token(db.get(User, env.owner_id))
    with httpx.Client(base_url=running.api_url, cookies={SESSION_COOKIE_NAME: token}, timeout=90) as client:
        yield client
    db.rollback()
    db.query(AuditLog).filter(AuditLog.user_id == env.owner_id).delete(synchronize_session=False)
    db.commit()


# --- Helpers ---------------------------------------------------------------------------------


def api_cases(*paths: str) -> list:
    """API scenarios that expect 200 from each path."""
    return [api(f"API-{i}", call(1, "GET", path), expected_status_codes=[200]) for i, path in enumerate(paths, 1)]


def backend_ids(db, env, site, *paths: str) -> dict[str, int]:
    """Saved and approved API tests: {path: TestCase ID}."""
    raw = save(db, env, site, "api_testing", *api_cases(*paths))
    return dict(zip(paths, (entry["test_case_db_id"] for entry in raw), strict=True))


def frontend_ids(db, env, site, *paths: str, text: str = "Welcome", prefix: str = "FE") -> dict[str, int]:
    """Saved and approved browser tests that open each path and expect this heading."""
    raw = save(db, env, site, "form_testing", *(
        case(f"{prefix}-{i}", "form_testing", step(1, "navigate", path), assertions=[shows(text)])
        for i, path in enumerate(paths, 1)
    ))
    return dict(zip(paths, (entry["test_case_db_id"] for entry in raw), strict=True))


SAVE = {"backend": backend_ids, "frontend": frontend_ids}


def enqueue(http, env, module: str, ids) -> dict:
    response = http.post(f"/api/v1/projects/{env.project_id}/jobs/run-{module}", json={"test_case_ids": list(ids)})
    assert response.status_code == 202, response.text
    return response.json()


def job_of(http, job_id: int) -> dict:
    response = http.get(f"/api/v1/jobs/{job_id}")
    assert response.status_code == 200, response.text
    return response.json()


def finished(http, job_id: int, timeout: float = 60) -> dict:
    def done():
        job = job_of(http, job_id)
        return job if job["status"] in TERMINAL else None

    return wait_for(done, timeout=timeout, message=f"job {job_id} to finish", interval=0.3)


def stored(run_id: int) -> SimpleNamespace:
    """The run as committed in MySQL: status, counters, [(TestCase ID, status)], evidence and bug reports."""
    with SessionLocal() as fresh:
        run = fresh.get(TestRun, run_id)
        results = fresh.query(TestResult).filter(TestResult.test_run_id == run_id).order_by(TestResult.id).all()
        return SimpleNamespace(
            status=run.status, finished=run.finished_at,
            counts=(run.total_tests, run.passed_tests, run.failed_tests, run.error_tests),
            results=[(r.test_case_id, r.status) for r in results],
            artifacts={r.test_case_id: [(a.artifact_type, a.file_path) for a in r.artifacts] for r in results},
            bugs=fresh.query(BugReport).filter(BugReport.test_result_id.in_([r.id for r in results])).count(),
        )


def stored_job(job_id: int) -> SimpleNamespace:
    with SessionLocal() as fresh:
        job = fresh.get(BackgroundJob, job_id)
        return SimpleNamespace(
            status=job.status, error=job.error_details or "", updated=job.updated_at, task_id=job.celery_task_id
        )


def backdate(job_id: int, seconds: int = 600) -> None:
    """As if this job's last heartbeat was long ago."""
    with SessionLocal() as fresh:
        fresh.get(BackgroundJob, job_id).updated_at = utc_now() - timedelta(seconds=seconds)
        fresh.commit()


def drained(pipeline, timeout: float = 45) -> None:
    wait_for(pipeline.idle, timeout=timeout, message="the queue to be empty and acknowledged")


def redeliver(pipeline, module: str, job: dict, ids) -> None:
    pipeline.deliver(TASK[module], job["id"], job["result_reference"]["run_id"], list(ids), False, True)


# Queues a plan with the real dispatcher in its own process, whose Celery uses the private Redis.
DISPATCH = """
import sys
from app.database.session import SessionLocal
from app.testing_library.execution_dispatcher import CapabilityExecutionDispatcher, CapabilityExecutionDispatchRequest
from app.workers.jobs_worker import _default_capability_registry
with SessionLocal() as db:
    request = CapabilityExecutionDispatchRequest.model_validate_json(sys.stdin.read())
    print(CapabilityExecutionDispatcher(db, _default_capability_registry(db)).dispatch(request).model_dump_json())
"""


def dispatch_plan(pipeline, env, site, items, ids) -> subprocess.CompletedProcess:
    request = CapabilityExecutionDispatchRequest(
        project_id=env.project_id, user_id=env.owner_id, allow_local=True, approved_test_case_db_ids=list(ids),
        plan=UnifiedTestPlan(
            plan_id=PLAN_ID, project_id=env.project_id, target_url=f"{site.base}/", capability_items=items
        ),
    )
    return subprocess.run(
        [sys.executable, "-c", DISPATCH], input=request.model_dump_json(), capture_output=True, text=True,
        cwd=BACKEND_DIR, env=pipeline.env, timeout=120,
    )


def dispatched(process) -> dict[str, dict]:
    assert process.returncode == 0, process.stderr[-3000:]
    return {j["capability_id"]: j for j in json.loads(process.stdout.strip().splitlines()[-1])["dispatched_jobs"]}


def start_api_job(via: str, db, env, site, http, pipeline, *paths: str) -> tuple[int, int, list[int]]:
    """Queue API tests the way the dashboard or the dispatcher does: (job ID, run ID, TestCase IDs)."""
    if via == "dashboard":
        ids = list(backend_ids(db, env, site, *paths).values())
        job = enqueue(http, env, "backend", ids)
        return job["id"], job["result_reference"]["run_id"], ids
    cases = api_cases(*paths)
    raw = save(db, env, site, "api_testing", *cases)
    ids = [entry["test_case_db_id"] for entry in raw]
    job = dispatched(dispatch_plan(pipeline, env, site, [item("api_testing", cases, raw)], ids))["api_testing"]
    return job["job_id"], job["run_id"], ids


# --- The pipeline itself ---------------------------------------------------------------------


def test_job_is_stored_published_to_redis_and_executed_by_the_worker(db, env, site, http, pipeline):
    ids = backend_ids(db, env, site, "/hold/1", "/missing", "/ok")

    # No worker yet: the job is in MySQL and its message is in Redis.
    job = enqueue(http, env, "backend", ids.values())
    assert (job["status"], job["progress_percent"]) == ("queued", 0)
    assert stored_job(job["id"]).task_id == job["celery_task_id"]
    assert pipeline.queued() == 1
    message = json.loads(pipeline.redis.lindex("celery", 0))
    assert message["headers"]["task"] == TASK["backend"]
    assert message["headers"]["id"] == job["celery_task_id"]
    assert site.visited == []

    worker = pipeline.start_worker()
    wait_for(lambda: site.visited, message="the first request")
    running = job_of(http, job["id"])
    assert running["status"] == "running" and running["started_at"] and 0 < running["progress_percent"] < 100
    assert pipeline.redis.hlen("unacked") == 1, "the message is kept until the job has finished"
    before = stored_job(job["id"])
    assert stored(job["result_reference"]["run_id"]).status == "running"
    wait_for(lambda: stored_job(job["id"]).updated > before.updated, timeout=10, message="a heartbeat")

    site.gate.set()
    done = finished(http, job["id"])
    assert (done["status"], done["progress_percent"]) == ("completed", 100) and done["completed_at"]
    run = stored(done["result_reference"]["run_id"])
    assert (run.status, run.counts) == ("completed", (3, 2, 1, 0))
    assert run.results == [(ids["/hold/1"], "passed"), (ids["/missing"], "failed"), (ids["/ok"], "passed")]
    assert run.bugs == 1
    assert site.visited == ["/hold/1", "/missing", "/ok"]

    data = http.get(f"/api/v1/jobs/{job['id']}/result").json()["data"]
    assert (data["run"]["passed_tests"], data["run"]["failed_tests"]) == (2, 1)
    assert [r["test_case_id"] for r in data["results"]] == list(ids.values())

    drained(pipeline)
    assert json.loads(pipeline.redis.get(f"celery-task-meta-{job['celery_task_id']}"))["status"] == "SUCCESS"
    assert f"{TASK['backend']}[{job['celery_task_id']}] succeeded" in worker.log


def test_frontend_job_runs_in_chromium_and_links_its_evidence(db, env, site, http, pipeline):
    pipeline.start_worker()
    good = frontend_ids(db, env, site, "/page")["/page"]
    bad = frontend_ids(db, env, site, "/other", text="Goodbye", prefix="BAD")["/other"]
    job = finished(http, enqueue(http, env, "frontend", [good, bad])["id"], timeout=120)
    run = stored(job["result_reference"]["run_id"])
    assert job["status"] == "completed", job["error_details"]
    assert run.results == [(good, "passed"), (bad, "failed")]
    assert (run.status, run.counts, run.bugs) == ("completed", (2, 1, 1, 0), 1)
    assert site.visited == ["/page", "/other"]
    for files in run.artifacts.values():
        assert {"screenshot", "video", "trace"} <= {kind for kind, _ in files}
        for _, path in files:
            assert (pipeline.storage / path).is_file(), path
    assert not set(run.artifacts[good]) & set(run.artifacts[bad])


def test_capability_plan_runs_through_the_dispatcher_and_worker(db, env, site, http, pipeline):
    pipeline.start_worker()
    requests = api_cases("/ok", "/missing")
    page = case("FE-1", "form_testing", step(1, "navigate", "/page"), assertions=[shows("Welcome")])
    request_raw = save(db, env, site, "api_testing", *requests)
    page_raw = save(db, env, site, "form_testing", page)
    ids = [e["test_case_db_id"] for e in request_raw + page_raw]
    jobs = dispatched(dispatch_plan(
        pipeline, env, site,
        [item("api_testing", requests, request_raw), item("form_testing", [page], page_raw)], ids,
    ))
    assert set(jobs) == {"api_testing", "form_testing"}
    for job in jobs.values():
        assert finished(http, job["job_id"], timeout=120)["status"] == "completed"
    api_run, page_run = stored(jobs["api_testing"]["run_id"]), stored(jobs["form_testing"]["run_id"])
    assert api_run.results == [(ids[0], "passed"), (ids[1], "failed")]
    assert (api_run.counts, api_run.bugs) == ((2, 1, 1, 0), 1)
    assert page_run.results == [(ids[2], "passed")] and page_run.counts == (1, 1, 0, 0)
    assert sorted(site.visited) == ["/missing", "/ok", "/page"]

    # The same capability message again: nothing runs twice.
    pipeline.deliver("workers.run_capability_plan_job", jobs["api_testing"]["job_id"])
    drained(pipeline)
    assert len(site.visited) == 3 and stored(jobs["api_testing"]["run_id"]).results == api_run.results


# --- Failures --------------------------------------------------------------------------------


def test_job_that_cannot_run_is_failed_and_sends_nothing(db, env, site, http, pipeline):
    """Approval is checked again by the worker, so a test rejected after queueing is not executed."""
    ids = backend_ids(db, env, site, "/ok")
    job = enqueue(http, env, "backend", ids.values())
    db.query(TestCase).filter(TestCase.id == ids["/ok"]).update({"approval_status": "rejected"})
    db.commit()
    pipeline.start_worker()
    done = finished(http, job["id"])
    assert done["status"] == "failed" and "unapproved" in done["error_details"]
    run = stored(job["result_reference"]["run_id"])
    assert (run.status, run.results, run.bugs) == ("failed", [], 0) and run.finished
    assert site.visited == []


# --- Cancellation ----------------------------------------------------------------------------


@pytest.mark.parametrize("module", ["backend", "frontend"])
def test_job_cancelled_before_execution_never_runs(db, env, site, http, pipeline, module):
    ids = SAVE[module](db, env, site, "/ok")
    job = enqueue(http, env, module, ids.values())
    assert http.post(f"/api/v1/jobs/{job['id']}/cancel").json()["status"] == "cancelled"
    pipeline.start_worker()
    drained(pipeline)
    assert site.visited == []
    assert stored_job(job["id"]).status == "cancelled"
    run = stored(job["result_reference"]["run_id"])
    assert (run.status, run.results) == ("cancelled", []) and run.finished


@pytest.mark.parametrize("module", ["backend", "frontend"])
@pytest.mark.parametrize("cancel", ["job", "run"])
def test_cancelling_during_execution_stops_the_remaining_tests(db, env, site, http, pipeline, module, cancel):
    pipeline.start_worker()
    ids = SAVE[module](db, env, site, "/hold/1", "/second", "/third")
    job = enqueue(http, env, module, ids.values())
    run_id = job["result_reference"]["run_id"]
    wait_for(lambda: site.visited, message="the first test")
    target = f"/api/v1/jobs/{job['id']}/cancel" if cancel == "job" else f"/api/v1/runs/{run_id}/cancel"
    assert http.post(target).json()["status"] == "cancelled"
    site.gate.set()
    drained(pipeline, timeout=90)

    assert site.visited == ["/hold/1"]
    assert stored_job(job["id"]).status == "cancelled"
    run = stored(run_id)
    assert (run.status, run.results) == ("cancelled", [(ids["/hold/1"], "passed")])
    assert run.counts == (3, 1, 0, 0) and run.finished


def test_cancelling_a_capability_job_during_execution(db, env, site, http, pipeline):
    pipeline.start_worker()
    job_id, run_id, ids = start_api_job("dispatcher", db, env, site, http, pipeline, "/hold/1", "/second")
    wait_for(lambda: site.visited, message="the first test")
    http.post(f"/api/v1/jobs/{job_id}/cancel")
    site.gate.set()
    drained(pipeline)
    assert site.visited == ["/hold/1"]
    assert stored_job(job_id).status == "cancelled"
    run = stored(run_id)
    assert (run.status, run.results) == ("cancelled", [(ids[0], "passed")])


# --- Duplicate delivery ----------------------------------------------------------------------


@pytest.mark.parametrize("module", ["backend", "frontend"])
def test_duplicate_delivery_during_and_after_execution_runs_once(db, env, site, http, pipeline, module):
    """Two workers, because one solo worker would not see the second message while the first job runs."""
    pipeline.start_worker()
    ids = SAVE[module](db, env, site, "/hold/1")
    job = enqueue(http, env, module, ids.values())
    wait_for(lambda: site.visited, message="the first execution")
    second = pipeline.start_worker()
    redeliver(pipeline, module, job, ids.values())
    wait_for(lambda: "succeeded in" in second.log or len(site.visited) > 1, message="the duplicate to be handled")
    assert site.visited == ["/hold/1"], "the duplicate executed the tests again"
    site.gate.set()
    assert finished(http, job["id"])["status"] == "completed"
    drained(pipeline)

    # Once more after it has finished, with a restarted worker.
    pipeline.stop_workers()
    pipeline.start_worker()
    redeliver(pipeline, module, job, ids.values())
    drained(pipeline)
    run = stored(job["result_reference"]["run_id"])
    assert site.visited == ["/hold/1"]
    assert (run.status, run.results, run.counts) == ("completed", [(ids["/hold/1"], "passed")], (1, 1, 0, 0))


def test_crawl_is_not_repeated_by_a_duplicate_delivery(env, site, http, pipeline):
    pipeline.start_worker()
    job = http.post(
        f"/api/v1/projects/{env.project_id}/jobs/discover",
        json={"start_url": f"{site.base}/hold/start", "max_depth": 1, "max_pages": 1},
    ).json()
    wait_for(lambda: site.visited, message="the crawl")
    second = pipeline.start_worker()
    seen = len(site.visited)
    pipeline.deliver("workers.crawl_website_job", job["id"])
    wait_for(lambda: "succeeded in" in second.log or len(site.visited) > seen, message="the duplicate to be handled")
    assert len(site.visited) == seen, "the duplicate crawled the website again"
    site.gate.set()
    assert finished(http, job["id"], timeout=120)["status"] == "completed"


@pytest.mark.parametrize("module", ["backend", "frontend"])
def test_runs_without_a_job_also_execute_once_and_respect_cancellation(db, env, site, http, pipeline, module):
    """The older asynchronous endpoints publish a run directly, without a BackgroundJob."""
    ids = list(SAVE[module](db, env, site, "/ok").values())
    cancelled, normal = (
        http.post(
            f"/api/v1/projects/{env.project_id}/{module}/runs", json={"test_case_ids": ids, "async_mode": True}
        ).json()
        for _ in range(2)
    )
    assert http.post(f"/api/v1/runs/{cancelled['id']}/cancel").json()["status"] == "cancelled"
    pipeline.start_worker()
    drained(pipeline, timeout=90)
    pipeline.deliver(f"workers.run_{module}_tests", normal["id"], ids, False, True)
    drained(pipeline, timeout=90)
    assert site.visited == ["/ok"]
    assert (stored(cancelled["id"]).status, stored(cancelled["id"]).results) == ("cancelled", [])
    run = stored(normal["id"])
    assert (run.status, run.results, run.counts) == ("completed", [(ids[0], "passed")], (1, 1, 0, 0))


def test_simultaneous_identical_requests_queue_one_job(db, env, site, http, pipeline):
    ids = backend_ids(db, env, site, "/ok")
    with ThreadPoolExecutor(6) as pool:
        jobs = list(pool.map(lambda _: enqueue(http, env, "backend", ids.values()), range(6)))
    assert len({j["id"] for j in jobs}) == 1
    assert pipeline.queued() == 1
    with SessionLocal() as fresh:
        assert fresh.query(TestRun).filter(TestRun.project_id == env.project_id).count() == 1


# --- Worker crash and stale jobs -------------------------------------------------------------


@pytest.mark.parametrize("via", ["dashboard", "dispatcher"])
def test_killed_worker_job_is_marked_failed_and_not_resumed(db, env, site, http, pipeline, via):
    worker = pipeline.start_worker()
    job_id, run_id, ids = start_api_job(via, db, env, site, http, pipeline, "/ok", "/hold/2", "/third")
    wait_for(lambda: len(site.visited) == 2, message="the second test")
    worker.kill()
    assert job_of(http, job_id)["status"] == "running", "nobody has noticed yet"

    # A new worker receives the message again, because the killed one never acknowledged it.
    assert pipeline.expire_unacknowledged() == 1
    replacement = pipeline.start_worker()
    wait_for(lambda: " received" in replacement.log, timeout=60, message="Redis to redeliver the message")
    wait_for(
        lambda: "succeeded in" in replacement.log or len(site.visited) > 2, message="the message to be handled"
    )
    assert site.visited == ["/ok", "/hold/2"], "the interrupted job was executed again"
    drained(pipeline)

    backdate(job_id)
    done = job_of(http, job_id)
    assert done["status"] == "failed" and "heartbeat" in done["error_details"]
    run = stored(run_id)
    assert (run.status, run.results, run.counts) == ("failed", [(ids[0], "passed")], (3, 1, 0, 0))

    # The same request starts a new job that runs normally.
    site.gate.set()
    again = enqueue(http, env, "backend", ids)
    assert again["id"] != job_id
    assert finished(http, again["id"])["status"] == "completed"
    assert stored(again["result_reference"]["run_id"]).counts == (3, 3, 0, 0)


@pytest.mark.parametrize("via", ["dashboard", "dispatcher"])
def test_paused_worker_cannot_turn_a_failed_job_into_a_completed_one(db, env, site, http, pipeline, via):
    """For example a laptop that slept: the job was already given up when its worker continues."""
    worker = pipeline.start_worker()
    job_id, run_id, ids = start_api_job(via, db, env, site, http, pipeline, "/hold/1", "/second")
    wait_for(lambda: site.visited, message="the first test")
    worker.suspend()
    backdate(job_id)
    assert job_of(http, job_id)["status"] == "failed"
    worker.resume()
    site.gate.set()
    drained(pipeline)

    after = stored_job(job_id)
    assert after.status == "failed" and "heartbeat" in after.error
    run = stored(run_id)
    assert run.status == "failed" and site.visited == ["/hold/1"]
    assert run.counts[1:] == (1, 0, 0) and run.results == [(ids[0], "passed")]


# --- Redis outages ---------------------------------------------------------------------------


@pytest.mark.parametrize("module", ["backend", "frontend"])
def test_publication_failure_is_reported_and_does_not_block_a_retry(db, env, site, http, pipeline, module):
    ids = list(SAVE[module](db, env, site, "/ok").values())
    pipeline.stop_redis()
    response = http.post(f"/api/v1/projects/{env.project_id}/jobs/run-{module}", json={"test_case_ids": ids})
    assert response.status_code == 503, response.text
    assert response.elapsed.total_seconds() < 15, "the request hung"
    assert "queue" in response.json()["error"]["message"].lower()
    assert "redis://" not in response.text
    (failed,) = http.get(f"/api/v1/projects/{env.project_id}/jobs").json()
    assert failed["status"] == "failed" and failed["completed_at"] and failed["error_details"]
    run = stored(failed["result_reference"]["run_id"])
    assert run.status == "failed" and run.finished

    pipeline.start_redis()
    pipeline.start_worker()
    again = enqueue(http, env, module, ids)
    assert again["id"] != failed["id"]
    assert finished(http, again["id"], timeout=90)["status"] == "completed"
    assert site.visited == ["/ok"] and stored_job(failed["id"]).status == "failed"


@pytest.mark.parametrize("path", ["discover", "capture-apis", "generate-frontend", "generate-backend"])
def test_publication_failure_of_other_jobs(env, site, http, pipeline, path):
    pipeline.stop_redis()
    response = http.post(f"/api/v1/projects/{env.project_id}/jobs/{path}", json={})
    assert response.status_code == 503, response.text
    (job,) = http.get(f"/api/v1/projects/{env.project_id}/jobs").json()
    assert job["status"] == "failed" and job["completed_at"]


@pytest.mark.parametrize("module", ["backend", "frontend"])
def test_publication_failure_of_a_run_without_a_job(db, env, site, http, pipeline, module):
    ids = list(SAVE[module](db, env, site, "/ok").values())
    pipeline.stop_redis()
    base = f"/api/v1/projects/{env.project_id}"
    response = http.post(f"{base}/{module}/runs", json={"test_case_ids": ids, "async_mode": True})
    assert response.status_code == 503, response.text
    response = http.post(f"{base}/runs/combined", json={f"{module}_test_case_ids": ids, "async_mode": True})
    assert response.status_code == 503, response.text
    assert [r["status"] for r in http.get(f"{base}/{module}/runs").json()] == ["failed", "failed"]


def test_dispatcher_publication_failure(db, env, site, http, pipeline):
    cases = api_cases("/ok")
    raw = save(db, env, site, "api_testing", *cases)
    pipeline.stop_redis()
    process = dispatch_plan(pipeline, env, site, [item("api_testing", cases, raw)], [raw[0]["test_case_db_id"]])
    assert process.returncode != 0 and "enqueue failed" in process.stderr
    (job,) = http.get(f"/api/v1/projects/{env.project_id}/jobs").json()
    assert job["status"] == "failed" and stored(job["result_reference"]["run_id"]).status == "failed"


def test_cancelling_works_during_a_redis_outage(db, env, site, http, pipeline):
    """The cancellation is in MySQL, so the message that comes back with Redis is skipped."""
    job = enqueue(http, env, "backend", backend_ids(db, env, site, "/ok").values())
    pipeline.stop_redis()
    response = http.post(f"/api/v1/jobs/{job['id']}/cancel")
    assert response.json()["status"] == "cancelled" and response.elapsed.total_seconds() < 15
    pipeline.start_redis()
    assert pipeline.queued() == 1
    pipeline.start_worker()
    drained(pipeline)
    assert site.visited == [] and stored(job["result_reference"]["run_id"]).status == "cancelled"


def test_redis_outage_during_execution_neither_loses_nor_repeats_the_job(db, env, site, http, pipeline):
    worker = pipeline.start_worker()
    ids = backend_ids(db, env, site, "/hold/1", "/second")
    job = enqueue(http, env, "backend", ids.values())
    wait_for(lambda: site.visited, message="the first test")
    pipeline.stop_redis()
    site.gate.set()
    done = finished(http, job["id"])  # progress and results are in MySQL, so the job finishes without Redis
    assert done["status"] == "completed"
    pipeline.start_redis()

    # The same worker process reconnects. Its unacknowledged message comes back and is skipped.
    pipeline.expire_unacknowledged()
    again = enqueue(http, env, "backend", [ids["/second"]])
    assert finished(http, again["id"], timeout=120)["status"] == "completed"
    drained(pipeline, timeout=90)
    assert worker.process.poll() is None
    assert site.visited == ["/hold/1", "/second", "/second"]
    run = stored(job["result_reference"]["run_id"])
    assert (run.status, run.counts, len(run.results)) == ("completed", (2, 2, 0, 0), 2)


def test_job_that_was_never_published_is_recovered(db, env, site, http, pipeline):
    """The API stopped between storing the job and publishing it; the same request must work again."""
    ids = backend_ids(db, env, site, "/ok")
    lost = enqueue(http, env, "backend", ids.values())
    pipeline.redis.flushall()
    with SessionLocal() as fresh:
        fresh.get(BackgroundJob, lost["id"]).celery_task_id = None
        fresh.commit()
    assert job_of(http, lost["id"])["status"] == "queued", "a job that was just stored is left alone"
    backdate(lost["id"])
    pipeline.start_worker()
    again = enqueue(http, env, "backend", ids.values())
    assert again["id"] != lost["id"]
    assert stored_job(lost["id"]).status == "failed"
    assert stored(lost["result_reference"]["run_id"]).status == "failed"
    assert finished(http, again["id"])["status"] == "completed"
