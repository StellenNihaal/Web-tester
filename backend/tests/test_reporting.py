import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.config import settings
from app.database.session import SessionLocal
from app.models.test_case import TestCase


@pytest.fixture(scope="module")
def local_buggy_target():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/broken":
                html = """
                <html><body>
                  <h1>Broken Page</h1>
                  <script>
                    console.error("Unhandled UI Exception");
                    fetch('/api/broken');
                  </script>
                </body></html>
                """
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(html.encode("utf-8"))
                return

            if self.path == "/api/broken":
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": "internal_failure"}).encode("utf-8"))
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


def test_bug_reports_evidence_filtering_and_exports(
    client: TestClient,
    local_buggy_target: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ALLOW_LOCAL_TARGETS", True)

    proj_resp = client.post(
        "/api/v1/projects",
        json={
            "name": "Reporting Test Project",
            "base_url": local_buggy_target,
            "api_base_url": local_buggy_target,
            "allowed_domains": ["127.0.0.1"],
        },
    )
    assert proj_resp.status_code == 201
    project_id = proj_resp.json()["id"]

    try:
        db = SessionLocal()
        try:
            fe_case = TestCase(
                project_id=project_id,
                module_type="frontend",
                title="[FE-010] Broken console page",
                description="Detects console and 500 errors",
                category="monitoring",
                severity="high",
                target_identifier="/broken",
                is_destructive=False,
                structured_definition={
                    "schema_version": "1.0",
                    "test_case_id": "FE-010",
                    "priority": "P0",
                    "start_url": "/broken",
                    "steps": [{"action": "assert_visible", "selector": "h1"}],
                    "checks": {"fail_on_console_error": True, "fail_on_network_5xx": True},
                },
                expected_result="Zero console or network errors",
                approval_status="pending",
                version=1,
            )
            be_case = TestCase(
                project_id=project_id,
                module_type="backend",
                title="[BE-010] Broken API endpoint",
                description="GET /api/broken expects 200",
                category="functional",
                severity="critical",
                target_identifier="GET /api/broken",
                is_destructive=False,
                structured_definition={
                    "schema_version": "1.0",
                    "test_case_id": "BE-010",
                    "priority": "P0",
                    "request": {"method": "GET", "path": "/api/broken"},
                    "assertions": {"expected_status_codes": [200]},
                },
                expected_result="HTTP 200 OK",
                approval_status="pending",
                version=1,
            )
            unapproved_case = TestCase(
                project_id=project_id,
                module_type="backend",
                title="[BE-999] Unapproved AI suggestion",
                description="Must never become a bug report",
                category="functional",
                severity="low",
                target_identifier="GET /api/broken",
                is_destructive=False,
                structured_definition={
                    "schema_version": "1.0",
                    "test_case_id": "BE-999",
                    "priority": "P3",
                    "request": {"method": "GET", "path": "/api/broken"},
                    "assertions": {"expected_status_codes": [200]},
                },
                expected_result="HTTP 200",
                approval_status="pending",
                version=1,
            )
            db.add_all([fe_case, be_case, unapproved_case])
            db.commit()
            for c in (fe_case, be_case):
                db.refresh(c)
            fe_id, be_id = fe_case.id, be_case.id
        finally:
            db.close()

        # Approve only fe_case and be_case
        batch = client.post(
            f"/api/v1/projects/{project_id}/test-cases/batch-approve",
            json={"test_case_ids": [fe_id, be_id]},
        )
        assert batch.status_code == 200

        # Execute both via combined run
        combined = client.post(
            f"/api/v1/projects/{project_id}/runs/combined",
            json={"frontend_test_case_ids": [fe_id], "backend_test_case_ids": [be_id]},
        )
        assert combined.status_code == 200

        # Verify exactly 2 confirmed bug reports were generated
        all_reports = client.get(f"/api/v1/projects/{project_id}/reports").json()
        assert len(all_reports) == 2

        fe_reports = client.get(f"/api/v1/projects/{project_id}/reports?module_type=frontend").json()
        be_reports = client.get(f"/api/v1/projects/{project_id}/reports?module_type=backend").json()
        assert len(fe_reports) == 1
        assert len(be_reports) == 1

        fe_rep = fe_reports[0]
        assert fe_rep["details_json"]["route"] == "/broken"
        assert fe_rep["details_json"]["confirmed_execution"] is True
        assert fe_rep["details_json"]["screenshot_artifact_id"] is not None
        assert fe_rep["details_json"]["video_artifact_id"] is not None
        assert fe_rep["details_json"]["trace_artifact_id"] is not None
        assert len(fe_rep["details_json"]["console_errors"]) >= 1

        be_rep = be_reports[0]
        assert be_rep["details_json"]["http_method"] == "GET"
        assert be_rep["details_json"]["endpoint"] == "/api/broken"
        assert be_rep["details_json"]["actual_status_code"] == 500
        assert be_rep["details_json"]["expected_status_codes"] == [200]
        assert be_rep["details_json"]["response_time_ms"] is not None

        # Evidence streaming endpoint
        ss_id = fe_rep["details_json"]["screenshot_artifact_id"]
        ss_resp = client.get(f"/api/v1/evidence/{ss_id}")
        assert ss_resp.status_code == 200
        assert ss_resp.headers["content-type"] == "image/png"
        assert len(ss_resp.content) > 100

        # AI-assisted explanation endpoint (uses deterministic fallback if no GEMINI_API_KEY)
        explain_resp = client.post(f"/api/v1/reports/{be_rep['id']}/explain")
        assert explain_resp.status_code == 200
        assert "ai_assisted_explanation" in explain_resp.json()["details_json"]

        # Status update & filtering
        patch_resp = client.patch(
            f"/api/v1/reports/{be_rep['id']}", json={"status": "acknowledged"}
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["status"] == "acknowledged"

        ack_only = client.get(f"/api/v1/projects/{project_id}/reports?status=acknowledged").json()
        assert len(ack_only) == 1

        # PDF export
        pdf_resp = client.get(f"/api/v1/projects/{project_id}/reports/export?format=pdf")
        assert pdf_resp.status_code == 200
        assert pdf_resp.headers["content-type"] == "application/pdf"
        assert pdf_resp.content.startswith(b"%PDF")

        # Excel (.xlsx) export
        xlsx_resp = client.get(f"/api/v1/projects/{project_id}/reports/export?format=xlsx")
        assert xlsx_resp.status_code == 200
        wb = load_workbook(io.BytesIO(xlsx_resp.content))
        ws = wb.active
        assert ws.max_row == 3  # 1 header + 2 bug reports

        # The export can be limited to one module
        export_url = f"/api/v1/projects/{project_id}/reports/export?format=json"
        assert len(client.get(export_url).json()) == 2
        only_frontend = client.get(f"{export_url}&module_type=frontend").json()
        assert [r["id"] for r in only_frontend] == [fe_rep["id"]]
        assert client.get(f"{export_url}&module_type=other").status_code == 422
    finally:
        client.delete(f"/api/v1/projects/{project_id}")
