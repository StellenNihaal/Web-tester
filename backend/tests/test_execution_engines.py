import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.database.session import SessionLocal
from app.models.test_case import TestCase
from app.workers.celery_app import celery_app
from app.workers.backend_worker import run_backend_tests_task


@pytest.fixture(scope="module")
def local_execution_target():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/":
                html = """
                <html>
                  <head><title>App Home</title></head>
                  <body>
                    <h1>Welcome</h1>
                    <a id="next-btn" href="/ok">Next</a>
                  </body>
                </html>
                """
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(html.encode("utf-8"))
                return

            if self.path == "/ok":
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<h2>OK Page</h2>")
                return

            if self.path == "/broken-console":
                html = """
                <html><body>
                  <h1>Broken</h1>
                  <script>
                    console.error("Boom JS Error");
                    fetch('/api/fail-500');
                  </script>
                </body></html>
                """
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(html.encode("utf-8"))
                return

            if self.path == "/api/items":
                if self.headers.get("Authorization") != "Bearer run-secret-token":
                    self.send_response(401)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"items": [{"id": 1}], "total": 1}).encode("utf-8"))
                return

            if self.path == "/api/fail-500":
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": "server_error"}).encode("utf-8"))
                return

            self.send_response(404)
            self.end_headers()

        def log_message(self, format, *args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()


def test_frontend_and_backend_execution_engines(
    client: TestClient,
    local_execution_target: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ALLOW_LOCAL_TARGETS", True)

    proj_resp = client.post(
        "/api/v1/projects",
        json={
            "name": "Execution Test Project",
            "base_url": local_execution_target,
            "api_base_url": local_execution_target,
            "allowed_domains": ["127.0.0.1"],
        },
    )
    assert proj_resp.status_code == 201
    project_id = proj_resp.json()["id"]

    try:
        be_auth = client.post(
            f"/api/v1/projects/{project_id}/auth-profiles/backend",
            json={
                "name": "Runner Bearer",
                "credentials": {"auth_type": "bearer", "token": "run-secret-token"},
            },
        )
        assert be_auth.status_code == 201
        be_auth_id = be_auth.json()["id"]

        db = SessionLocal()
        try:
            fe_pass = TestCase(
                project_id=project_id,
                module_type="frontend",
                title="[FE-001] Home navigation",
                description="Verify home and click next",
                category="navigation",
                severity="medium",
                target_identifier="/",
                is_destructive=False,
                structured_definition={
                    "schema_version": "1.0",
                    "test_case_id": "FE-001",
                    "priority": "P0",
                    "start_url": "/",
                    "steps": [
                        {"action": "assert_visible", "selector": "h1"},
                        {"action": "assert_text", "selector": "h1", "expected_text": "Welcome"},
                        {"action": "click", "selector": "#next-btn"},
                        {"action": "assert_url", "expected_pattern": "/ok"},
                    ],
                    "checks": {"fail_on_console_error": True, "fail_on_network_5xx": True},
                },
                expected_result="Navigates to /ok without errors",
                approval_status="pending",
                version=1,
            )
            fe_fail = TestCase(
                project_id=project_id,
                module_type="frontend",
                title="[FE-002] Console & network monitor",
                description="Detects JS console error",
                category="monitoring",
                severity="high",
                target_identifier="/broken-console",
                is_destructive=False,
                structured_definition={
                    "schema_version": "1.0",
                    "test_case_id": "FE-002",
                    "priority": "P1",
                    "start_url": "/broken-console",
                    "steps": [{"action": "assert_visible", "selector": "h1"}],
                    "checks": {"fail_on_console_error": True, "fail_on_network_5xx": True},
                },
                expected_result="No console or 5xx errors",
                approval_status="pending",
                version=1,
            )
            be_pass = TestCase(
                project_id=project_id,
                module_type="backend",
                title="[BE-001] Items schema & auth",
                description="GET /api/items validates schema",
                category="functional",
                severity="high",
                target_identifier="GET /api/items",
                is_destructive=False,
                structured_definition={
                    "schema_version": "1.0",
                    "test_case_id": "BE-001",
                    "priority": "P0",
                    "request": {"method": "GET", "path": "/api/items"},
                    "assertions": {
                        "expected_status_codes": [200],
                        "max_response_time_ms": 5000,
                        "required_json_keys": ["items", "total"],
                        "json_schema": {
                            "type": "object",
                            "required": ["items", "total"],
                            "properties": {
                                "items": {"type": "array"},
                                "total": {"type": "integer"},
                            },
                        },
                    },
                },
                expected_result="200 JSON matching schema",
                approval_status="pending",
                version=1,
            )
            be_fail = TestCase(
                project_id=project_id,
                module_type="backend",
                title="[BE-002] Failing 500 check",
                description="GET /api/fail-500 expects 200",
                category="negative",
                severity="medium",
                target_identifier="GET /api/fail-500",
                is_destructive=False,
                structured_definition={
                    "schema_version": "1.0",
                    "test_case_id": "BE-002",
                    "priority": "P2",
                    "request": {"method": "GET", "path": "/api/fail-500"},
                    "assertions": {"expected_status_codes": [200]},
                },
                expected_result="HTTP 200",
                approval_status="pending",
                version=1,
            )
            db.add_all([fe_pass, fe_fail, be_pass, be_fail])
            db.commit()
            for c in (fe_pass, fe_fail, be_pass, be_fail):
                db.refresh(c)
            fe_pass_id, fe_fail_id, be_pass_id, be_fail_id = (
                fe_pass.id,
                fe_fail.id,
                be_pass.id,
                be_fail.id,
            )
        finally:
            db.close()

        # 1. Unapproved test must be blocked from execution
        blocked = client.post(
            f"/api/v1/projects/{project_id}/frontend/runs",
            json={"test_case_ids": [fe_pass_id]},
        )
        assert blocked.status_code == 409

        # Approve all 4 test cases
        batch = client.post(
            f"/api/v1/projects/{project_id}/test-cases/batch-approve",
            json={"test_case_ids": [fe_pass_id, fe_fail_id, be_pass_id, be_fail_id]},
        )
        assert batch.status_code == 200

        # 2. Run Frontend Engine independently
        fe_run = client.post(
            f"/api/v1/projects/{project_id}/frontend/runs",
            json={"test_case_ids": [fe_pass_id, fe_fail_id], "browser": "chromium"},
        )
        assert fe_run.status_code == 201
        fe_run_data = fe_run.json()
        assert fe_run_data["status"] == "completed"
        assert fe_run_data["total_tests"] == 2
        assert fe_run_data["passed_tests"] == 1
        assert fe_run_data["failed_tests"] == 1

        fe_results = client.get(f"/api/v1/runs/{fe_run_data['id']}/results").json()
        by_case = {r["test_case_id"]: r for r in fe_results}
        assert by_case[fe_pass_id]["status"] == "passed"
        assert by_case[fe_fail_id]["status"] == "failed"
        assert any(entry["message"] == "Boom JS Error" for entry in (by_case[fe_fail_id]["console_errors"] or []))

        # Verify screenshot, trace, and video artifacts exist on disk
        artifact_types = {a["artifact_type"] for a in by_case[fe_fail_id]["artifacts"]}
        assert {"screenshot", "trace", "video"}.issubset(artifact_types)
        storage_root = Path(settings.STORAGE_DIR).resolve()
        for art in by_case[fe_fail_id]["artifacts"]:
            assert (storage_root / art["file_path"]).exists()

        # 3. Run Backend Engine independently
        be_run = client.post(
            f"/api/v1/projects/{project_id}/backend/runs",
            json={"test_case_ids": [be_pass_id, be_fail_id], "auth_profile_id": be_auth_id},
        )
        assert be_run.status_code == 201
        be_run_data = be_run.json()
        assert be_run_data["status"] == "completed"
        assert be_run_data["passed_tests"] == 1
        assert be_run_data["failed_tests"] == 1

        be_results = client.get(f"/api/v1/runs/{be_run_data['id']}/results").json()
        be_by_case = {r["test_case_id"]: r for r in be_results}
        assert be_by_case[be_pass_id]["status"] == "passed"
        assert be_by_case[be_pass_id]["http_status_code"] == 200
        assert be_by_case[be_pass_id]["response_time_ms"] is not None
        assert be_by_case[be_pass_id]["redacted_request"]["headers"]["Authorization"] == "***REDACTED***"
        assert be_by_case[be_fail_id]["status"] == "failed"
        assert be_by_case[be_fail_id]["http_status_code"] == 500

        # 4. Run both engines together via combined endpoint
        combined = client.post(
            f"/api/v1/projects/{project_id}/runs/combined",
            json={
                "frontend_test_case_ids": [fe_pass_id],
                "backend_test_case_ids": [be_pass_id],
                "backend_auth_profile_id": be_auth_id,
            },
        )
        assert combined.status_code == 200
        assert combined.json()["frontend_run"]["passed_tests"] == 1
        assert combined.json()["backend_run"]["passed_tests"] == 1

        # 5. Verify Celery task execution in eager mode
        celery_app.conf.task_always_eager = True
        try:
            task_res = run_backend_tests_task.delay(
                be_run_data["id"], [be_pass_id], False, True
            )
            assert task_res.get()["status"] == "completed"
        finally:
            celery_app.conf.task_always_eager = False
    finally:
        client.delete(f"/api/v1/projects/{project_id}")
