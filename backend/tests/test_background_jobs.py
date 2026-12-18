import http.server
import json
import socketserver
import threading
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.database.base import utc_now
from app.database.session import SessionLocal
from app.main import app
from app.models.discovery import DiscoveredEndpoint, DiscoveredPage
from app.models.job import BackgroundJob
from app.models.test_case import TestCase
from app.models.user import User
from app.security.access_control import get_current_user
from app.services.test_generator import GeminiClient
from app.workers import jobs_worker


@pytest.fixture(scope="module")
def sample_crawl_site():
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            html = (
                "<html><head><title>BG Crawl Home</title></head>"
                "<body><h1>Home</h1><a href='/about'>About</a></body></html>"
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(html.encode("utf-8"))

        def log_message(self, format, *args) -> None:
            return

    server = socketserver.TCPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()


def test_background_jobs_enqueue_dedup_progress_result_cancel_and_auth(
    client: TestClient,
    sample_crawl_site: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ALLOW_LOCAL_TARGETS", True)

    proj = client.post(
        "/api/v1/projects",
        json={
            "name": "BG Jobs Project",
            "base_url": sample_crawl_site,
            "api_base_url": sample_crawl_site,
            "allowed_domains": ["127.0.0.1"],
        },
    )
    assert proj.status_code == 201
    project_id = proj.json()["id"]

    try:
        # Mock Celery .delay so unit test controls execution timing deterministically
        dispatched: list[tuple[str, tuple]] = []

        def fake_delay(name: str):
            def _inner(*args):
                dispatched.append((name, args))
                return SimpleNamespace(id=f"task-{name}-{len(dispatched)}")

            return _inner

        monkeypatch.setattr("app.api.jobs.crawl_website_job_task.delay", fake_delay("crawl"))
        monkeypatch.setattr("app.api.jobs.generate_frontend_tests_job_task.delay", fake_delay("gen_fe"))
        monkeypatch.setattr("app.api.jobs.generate_backend_tests_job_task.delay", fake_delay("gen_be"))

        # 1. Enqueue website crawl (202 Accepted) + duplicate submission returns same job ID
        r1 = client.post(
            f"/api/v1/projects/{project_id}/jobs/discover",
            json={"max_depth": 1, "max_pages": 2, "timeout_ms": 5000},
        )
        assert r1.status_code == 202
        job1 = r1.json()
        assert job1["status"] == "queued"
        assert job1["job_type"] == "website_crawl"

        r1_dup = client.post(
            f"/api/v1/projects/{project_id}/jobs/discover",
            json={"max_depth": 1, "max_pages": 2, "timeout_ms": 5000},
        )
        assert r1_dup.status_code == 202
        assert r1_dup.json()["id"] == job1["id"]

        # Active jobs lists the queued job
        active = client.get("/api/v1/jobs/active")
        assert active.status_code == 200
        assert any(j["id"] == job1["id"] for j in active.json())

        # Execute crawl worker synchronously (simulating Celery worker)
        crawl_res = jobs_worker.execute_crawl_job_sync(job1["id"])
        assert crawl_res["pages_discovered"] >= 1

        # Verify completed status & result
        status_resp = client.get(f"/api/v1/jobs/{job1['id']}")
        assert status_resp.status_code == 200
        assert status_resp.json()["status"] == "completed"
        assert status_resp.json()["progress_percent"] == 100

        res_resp = client.get(f"/api/v1/jobs/{job1['id']}/result")
        assert res_resp.status_code == 200
        assert res_resp.json()["data"]["pages_discovered"] >= 1

        # Retry safety: running execute_crawl_job_sync again on completed job skips cleanly
        retry_res = jobs_worker.execute_crawl_job_sync(job1["id"])
        assert retry_res.get("skipped") is True

        # 2. Frontend AI generation job
        def fake_gemini(self, system_prompt: str, user_prompt: str) -> str:
            return json.dumps(
                {
                    "test_cases": [
                        {
                            "test_case_id": "FE-201",
                            "title": "Verify crawl home loads",
                            "description": "Checks home page renders",
                            "category": "navigation",
                            "priority": "P0",
                            "severity": "medium",
                            "target_route": "/",
                            "preconditions": [],
                            "steps": [{"action": "navigate", "url": "/"}],
                            "expected_result": "Home loads",
                        }
                    ]
                }
            )

        monkeypatch.setattr(GeminiClient, "generate_json", fake_gemini)
        fe_job = client.post(
            f"/api/v1/projects/{project_id}/jobs/generate-frontend",
            json={"max_cases": 3},
        )
        assert fe_job.status_code == 202
        fe_job_id = fe_job.json()["id"]
        jobs_worker.execute_generate_frontend_job_sync(fe_job_id)
        fe_res = client.get(f"/api/v1/jobs/{fe_job_id}/result")
        assert fe_res.status_code == 200
        assert fe_res.json()["data"]["generated_count"] == 1

        # 3. Failed backend generation job (no endpoints) reports error_details cleanly
        be_job = client.post(
            f"/api/v1/projects/{project_id}/jobs/generate-backend",
            json={"max_cases": 3},
        )
        assert be_job.status_code == 202
        be_job_id = be_job.json()["id"]
        jobs_worker.execute_generate_backend_job_sync(be_job_id)
        be_status = client.get(f"/api/v1/jobs/{be_job_id}")
        assert be_status.status_code == 200
        assert be_status.json()["status"] == "failed"
        assert "No discovered API endpoints" in be_status.json()["error_details"]

        # 4. Cancel job
        fe_job2 = client.post(
            f"/api/v1/projects/{project_id}/jobs/generate-frontend",
            json={"max_cases": 2, "focus": "Focus on routes: " + ", ".join(f"/settings/page-{n}" for n in range(100))},
        )
        assert fe_job2.status_code == 202
        cancel_resp = client.post(f"/api/v1/jobs/{fe_job2.json()['id']}/cancel")
        assert cancel_resp.status_code == 200
        assert cancel_resp.json()["status"] == "cancelled"

        # 5. Unauthorized access -> 403
        other_user = User(
            id=88888,
            email="other.bg@webtester.local",
            hashed_password="!",
            full_name="Other",
            role="tester",
            is_active=True,
        )
        app.dependency_overrides[get_current_user] = lambda: other_user
        try:
            assert client.get(f"/api/v1/jobs/{job1['id']}").status_code == 403
            assert client.get(f"/api/v1/projects/{project_id}/jobs").status_code == 403
            assert client.post(f"/api/v1/jobs/{job1['id']}/cancel").status_code == 403
        finally:
            app.dependency_overrides.pop(get_current_user, None)
    finally:
        client.delete(f"/api/v1/projects/{project_id}")


def test_legacy_discovery_and_generation_delegate_to_persistent_jobs(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify legacy /frontend/discover, /frontend/generate-tests, and /backend/generate-tests
    delegate directly to the persistent Celery job pipeline with Deprecation headers and shared idempotency."""
    proj = client.post(
        "/api/v1/projects",
        json={
            "name": "Legacy Delegation Project",
            "base_url": "https://example.com",
            "api_base_url": "https://api.example.com",
            "allowed_domains": ["example.com", "api.example.com"],
        },
    )
    assert proj.status_code == 201
    project_id = proj.json()["id"]

    try:
        dispatched: list[tuple[str, int]] = []
        monkeypatch.setattr(
            "app.api.jobs.crawl_website_job_task.delay",
            lambda job_id: (dispatched.append(("crawl", job_id)), SimpleNamespace(id=f"c-{job_id}"))[1],
        )
        monkeypatch.setattr(
            "app.api.jobs.generate_frontend_tests_job_task.delay",
            lambda job_id: (dispatched.append(("gen_fe", job_id)), SimpleNamespace(id=f"fe-{job_id}"))[1],
        )
        monkeypatch.setattr(
            "app.api.jobs.generate_backend_tests_job_task.delay",
            lambda job_id: (dispatched.append(("gen_be", job_id)), SimpleNamespace(id=f"be-{job_id}"))[1],
        )

        # Legacy crawl delegates & deduplicates with canonical /jobs/discover
        legacy_crawl = client.post(
            f"/api/v1/projects/{project_id}/frontend/discover",
            json={"max_depth": 1, "max_pages": 5},
        )
        assert legacy_crawl.status_code == 202
        assert legacy_crawl.headers.get("Deprecation") == "true"
        assert f"/api/v1/projects/{project_id}/jobs/discover" in legacy_crawl.headers.get("Link", "")

        canonical_crawl = client.post(
            f"/api/v1/projects/{project_id}/jobs/discover",
            json={"max_depth": 1, "max_pages": 5},
        )
        assert canonical_crawl.status_code == 202
        assert canonical_crawl.json()["id"] == legacy_crawl.json()["id"]

        # Legacy frontend generation delegates & deduplicates with canonical /jobs/generate-frontend
        legacy_fe = client.post(
            f"/api/v1/projects/{project_id}/frontend/generate-tests",
            json={"max_cases": 4},
        )
        assert legacy_fe.status_code == 202
        assert legacy_fe.headers.get("Deprecation") == "true"
        assert f"/api/v1/projects/{project_id}/jobs/generate-frontend" in legacy_fe.headers.get("Link", "")

        canonical_fe = client.post(
            f"/api/v1/projects/{project_id}/jobs/generate-frontend",
            json={"max_cases": 4},
        )
        assert canonical_fe.status_code == 202
        assert canonical_fe.json()["id"] == legacy_fe.json()["id"]

        # Legacy backend generation delegates & deduplicates with canonical /jobs/generate-backend
        legacy_be = client.post(
            f"/api/v1/projects/{project_id}/backend/generate-tests",
            json={"max_cases": 4},
        )
        assert legacy_be.status_code == 202
        assert legacy_be.headers.get("Deprecation") == "true"
        assert f"/api/v1/projects/{project_id}/jobs/generate-backend" in legacy_be.headers.get("Link", "")

        canonical_be = client.post(
            f"/api/v1/projects/{project_id}/jobs/generate-backend",
            json={"max_cases": 4},
        )
        assert canonical_be.status_code == 202
        assert canonical_be.json()["id"] == legacy_be.json()["id"]

        assert len(dispatched) == 3
    finally:
        client.delete(f"/api/v1/projects/{project_id}")


def test_stale_running_job_crash_recovery_heartbeat_and_idempotent_skip(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify crashed RUNNING jobs are reconciled, linked TestRun transitions to failed,
    new submissions are not blocked by stale jobs, and finished jobs are never re-executed."""
    from datetime import timedelta
    import time as _time
    from app.models.execution import TestRun

    proj = client.post(
        "/api/v1/projects",
        json={
            "name": "Stale Recovery Project",
            "base_url": "https://example.com",
            "allowed_domains": ["example.com"],
        },
    )
    assert proj.status_code == 201
    project_id = proj.json()["id"]

    try:
        dispatched: list[int] = []
        monkeypatch.setattr(
            "app.api.jobs.crawl_website_job_task.delay",
            lambda jid: (dispatched.append(jid), SimpleNamespace(id=f"c-{jid}"))[1],
        )

        # 1. Enqueue a job and simulate worker crash leaving it 'running' with stale updated_at
        r1 = client.post(
            f"/api/v1/projects/{project_id}/jobs/discover",
            json={"max_depth": 1, "max_pages": 3},
        )
        assert r1.status_code == 202
        stale_job_id = r1.json()["id"]

        db = SessionLocal()
        try:
            job = db.query(BackgroundJob).filter(BackgroundJob.id == stale_job_id).first()
            assert job is not None
            run = TestRun(
                project_id=project_id,
                module_type="frontend",
                status="running",
                total_tests=1,
                created_by=job.user_id,
            )
            db.add(run)
            db.commit()
            db.refresh(run)
            run_id = run.id

            job.status = "running"
            job.started_at = utc_now() - timedelta(minutes=10)
            job.updated_at = utc_now() - timedelta(minutes=10)
            job.result_reference = {"run_id": run_id}
            db.commit()
        finally:
            db.close()

        # 2. Polling status triggers stale-job reconciliation -> job & linked TestRun marked failed
        status_resp = client.get(f"/api/v1/jobs/{stale_job_id}")
        assert status_resp.status_code == 200
        assert status_resp.json()["status"] == "failed"
        assert "worker heartbeat" in (status_resp.json()["error_details"] or "").lower()

        db = SessionLocal()
        try:
            run_row = db.query(TestRun).filter(TestRun.id == run_id).first()
            assert run_row is not None
            assert run_row.status == "failed"
        finally:
            db.close()

        # 3. Failed/stale job does not block a fresh submission with the same payload
        r2 = client.post(
            f"/api/v1/projects/{project_id}/jobs/discover",
            json={"max_depth": 1, "max_pages": 3},
        )
        assert r2.status_code == 202
        new_job_id = r2.json()["id"]
        assert new_job_id != stale_job_id

        # 4. Idempotent guard: already-failed job is skipped if redelivered
        skipped = jobs_worker.execute_crawl_job_sync(stale_job_id)
        assert skipped.get("skipped") is True

        # 5. Heartbeat updates updated_at on an active running job
        db = SessionLocal()
        try:
            j2 = db.query(BackgroundJob).filter(BackgroundJob.id == new_job_id).first()
            assert j2 is not None
            j2.status = "running"
            old_ts = utc_now() - timedelta(seconds=30)
            j2.updated_at = old_ts
            db.commit()
        finally:
            db.close()

        with jobs_worker._JobHeartbeat(new_job_id, interval_s=1):
            _time.sleep(1.3)

        db = SessionLocal()
        try:
            j2_after = db.query(BackgroundJob).filter(BackgroundJob.id == new_job_id).first()
            assert j2_after is not None
            assert j2_after.updated_at > old_ts
        finally:
            db.close()
    finally:
        client.delete(f"/api/v1/projects/{project_id}")
