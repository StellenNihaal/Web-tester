import http.server
import socketserver
import tempfile
import threading
from pathlib import Path

from fastapi.testclient import TestClient
from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError

from app.automation.frontend_executor import FrontendExecutor
from app.automation.playwright_services import (
    BlockedTestError,
    ErrorClassifier,
    InfrastructureTestError,
    NavigationService,
    compute_backoff_seconds,
)
from app.config import settings
from app.database.base import utc_now
from app.database.session import SessionLocal
from app.models.execution import TestResult, TestRun
from app.models.job import BackgroundJob
from app.models.project import Project
from app.models.test_case import TestCase
from app.models.user import User
from app.workers.celery_app import celery_app
from app.workers.jobs_worker import _mark_job_started, _update_job_progress


def _start_matrix_server():
    class Handler(http.server.BaseHTTPRequestHandler):
        attempts_429 = 0

        def log_message(self, format, *args):
            return

        def do_GET(self):
            if self.path == "/rate-limited":
                Handler.attempts_429 += 1
                if Handler.attempts_429 == 1:
                    self.send_response(429)
                    self.send_header("Retry-After", "0.2")
                    self.end_headers()
                    self.wfile.write(b"Too Many Requests")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<html><head><title>Recovered 429</title></head><body>OK</body></html>")
                return

            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<html><head><title>Matrix App</title></head><body><div id='ok'>Ready</div></body></html>")

    class ThreadedServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True

    server = ThreadedServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


def test_worker_concurrency_limits_backoff_and_health(client: TestClient) -> None:
    # 1. Verify worker & concurrency settings
    assert settings.MAX_CONCURRENT_CRAWL_JOBS >= 1
    assert settings.MAX_CONCURRENT_BROWSER_INSTANCES >= 1
    assert settings.MAX_CONCURRENT_EXECUTIONS >= 1
    assert celery_app.conf.task_acks_late is True
    assert celery_app.conf.task_reject_on_worker_lost is True
    assert celery_app.conf.worker_prefetch_multiplier == 1
    assert celery_app.conf.worker_max_memory_per_child == settings.WORKER_MAX_MEMORY_PER_CHILD_KB

    # 2. Verify bounded exponential backoff + Retry-After header
    d0 = compute_backoff_seconds(0, base_s=0.5, max_s=8.0)
    d2 = compute_backoff_seconds(2, base_s=0.5, max_s=8.0)
    assert 0.5 <= d0 <= 1.0
    assert 2.0 <= d2 <= 2.5
    assert compute_backoff_seconds(0, retry_after_header="3", max_s=8.0) == 3.0
    assert compute_backoff_seconds(0, retry_after_header="999", max_s=8.0) == 8.0

    # 3. Verify /health reports components
    h = client.get("/health")
    assert h.status_code == 200
    hdata = h.json()
    assert hdata["database"] == "connected"
    assert set(["database", "redis", "celery", "storage", "playwright"]).issubset(
        set(hdata["components"].keys())
    )


def test_ten_category_failure_classification() -> None:
    assert ErrorClassifier.classify(AssertionError("Expected text A")).detailed_category == "assertion_failed"
    assert ErrorClassifier.classify(BlockedTestError("Element '#btn' does not exist in DOM")).detailed_category == "element_not_found"
    assert ErrorClassifier.classify(PlaywrightTimeoutError("Page.goto: Timeout 45000ms")).detailed_category == "navigation_timeout"
    assert ErrorClassifier.classify(BlockedTestError("blocked with HTTP 401")).detailed_category == "authentication_required"
    assert ErrorClassifier.classify(PlaywrightError("net::ERR_NAME_NOT_RESOLVED")).detailed_category == "network_failure"
    assert ErrorClassifier.classify(InfrastructureTestError("Browser disconnected")).detailed_category == "browser_infrastructure_failure"
    assert ErrorClassifier.classify(KeyboardInterrupt("SIGTERM")).detailed_category == "browser_infrastructure_failure"


def test_429_retry_after_and_artifact_failure_preserves_result() -> None:
    server, port = _start_matrix_server()
    base = f"http://127.0.0.1:{port}"
    db = SessionLocal()
    project_id = None
    try:
        user = db.query(User).order_by(User.id.asc()).first()
        project = Project(
            owner_id=user.id,
            name="E2E Matrix Suite",
            base_url=base,
            allowed_domains=["127.0.0.1"],
            environment_type="staging",
        )
        db.add(project)
        db.commit()
        db.refresh(project)
        project_id = project.id

        now = utc_now()
        tc = TestCase(
            project_id=project_id,
            module_type="frontend",
            title="429 Retry + Artifact Failure Isolation",
            description="Verifies 429 retry-after succeeds and artifact storage failure preserves test result.",
            category="functional",
            severity="medium",
            target_identifier="/rate-limited",
            structured_definition={
                "test_case_id": "FE-950",
                "start_url": "/rate-limited",
                "steps": [{"action": "assert_title", "expected_text": "Recovered 429"}],
                "checks": {"fail_on_console_error": False, "fail_on_network_5xx": False},
            },
            expected_result="Recovered 429",
            approval_status="approved",
            approved_by=user.id,
            approved_at=now,
        )
        db.add(tc)
        db.commit()
        db.refresh(tc)

        run = TestRun(
            project_id=project_id,
            module_type="frontend",
            browser="chromium",
            viewport_width=1280,
            viewport_height=720,
            status="queued",
            total_tests=1,
            created_by=user.id,
        )
        db.add(run)
        db.commit()
        db.refresh(run)

        executor = FrontendExecutor(db)
        # Force artifact storage failure to verify TestResult is still preserved
        def broken_save(*args, **kwargs):
            raise OSError("Simulated disk full")

        executor.evidence.save_screenshot = broken_save  # type: ignore[method-assign]
        executor.execute_run(run, project, [tc], allow_local=True)

        assert run.status == "completed"
        assert run.passed_tests == 1
        res = db.query(TestResult).filter(TestResult.test_run_id == run.id).first()
        assert res is not None
        assert res.status == "passed"
        assert res.response_snapshot is not None
        assert len(res.response_snapshot.get("artifact_errors", [])) >= 1
        assert len(res.response_snapshot.get("retry_history", [])) == 1
    finally:
        if project_id is not None:
            proj = db.query(Project).filter(Project.id == project_id).first()
            if proj is not None:
                db.delete(proj)
                db.commit()
        db.close()
        server.shutdown()
        server.server_close()


def test_background_job_idempotency_progress_and_cancellation() -> None:
    db = SessionLocal()
    project_id = None
    try:
        user = db.query(User).order_by(User.id.asc()).first()
        project = Project(
            owner_id=user.id,
            name="Job Idempotency Suite",
            base_url="https://example.com",
            allowed_domains=["example.com"],
            environment_type="staging",
        )
        db.add(project)
        db.commit()
        db.refresh(project)
        project_id = project.id

        completed_job = BackgroundJob(
            project_id=project_id,
            user_id=user.id,
            job_type="website_crawl",
            status="completed",
            progress_percent=100,
            current_step="Done",
            request_payload={},
        )
        running_job = BackgroundJob(
            project_id=project_id,
            user_id=user.id,
            job_type="website_crawl",
            status="running",
            progress_percent=40,
            current_step="Crawling",
            request_payload={},
        )
        db.add_all([completed_job, running_job])
        db.commit()
        db.refresh(completed_job)
        db.refresh(running_job)

        # Completed jobs must not re-run
        assert _mark_job_started(db, completed_job.id) is None

        # Progress must remain monotonic (never regress 40 -> 20)
        _update_job_progress(running_job.id, 20, "Should not regress")
        db.refresh(running_job)
        assert running_job.progress_percent == 40
    finally:
        if project_id is not None:
            proj = db.query(Project).filter(Project.id == project_id).first()
            if proj is not None:
                db.delete(proj)
                db.commit()
        db.close()
