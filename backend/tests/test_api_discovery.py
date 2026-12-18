import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.workers import jobs_worker

OPENAPI_YAML = """
openapi: 3.0.3
info:
  title: Sample API
  version: 1.0.0
security:
  - bearerAuth: []
components:
  securitySchemes:
    bearerAuth:
      type: http
      scheme: bearer
  schemas:
    UserInput:
      type: object
      properties:
        email:
          type: string
    UserResponse:
      type: object
      properties:
        id:
          type: integer
        email:
          type: string
paths:
  /users:
    get:
      summary: List users
      security: []
      parameters:
        - name: limit
          in: query
          required: false
          schema:
            type: integer
      responses:
        "200":
          description: OK
          content:
            application/json:
              schema:
                $ref: "#/components/schemas/UserResponse"
    post:
      summary: Create user
      requestBody:
        required: true
        content:
          application/json:
            schema:
              $ref: "#/components/schemas/UserInput"
      responses:
        "201":
          description: Created
          content:
            application/json:
              schema:
                $ref: "#/components/schemas/UserResponse"
  /users/{id}:
    delete:
      summary: Delete user
      parameters:
        - name: id
          in: path
          required: true
          schema:
            type: integer
      responses:
        "204":
          description: Deleted
"""

POSTMAN_COLLECTION = {
    "info": {
        "name": "Sample Collection",
        "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
    },
    "auth": {"type": "bearer", "bearer": [{"key": "token", "value": "secret-token"}]},
    "item": [
        {
            "name": "Orders",
            "item": [
                {
                    "name": "Create Order",
                    "request": {
                        "method": "POST",
                        "header": [
                            {"key": "Content-Type", "value": "application/json"},
                            {"key": "Authorization", "value": "Bearer super-secret-jwt"},
                        ],
                        "url": {
                            "raw": "{{baseUrl}}/api/orders?dryRun=true",
                            "path": ["api", "orders"],
                            "query": [{"key": "dryRun", "value": "true"}],
                        },
                        "body": {
                            "mode": "raw",
                            "raw": json.dumps({"sku": "ABC-123", "qty": 2}),
                        },
                    },
                }
            ],
        }
    ],
}


@pytest.fixture(scope="module")
def local_api_site():
    html_page = """
    <html>
      <head><title>SPA App</title></head>
      <body>
        <h1>App</h1>
        <script>
          fetch('/api/items?page=1');
          fetch('/api/items', {
            method: 'POST',
            headers: {
              'Content-Type': 'application/json',
              'Authorization': 'Bearer client-secret-token'
            },
            body: JSON.stringify({ name: 'Widget', price: 10 })
          });
        </script>
      </body>
    </html>
    """

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/":
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(html_page.encode("utf-8"))
            elif self.path == "/openapi.yaml":
                self.send_response(200)
                self.send_header("Content-Type", "application/yaml")
                self.end_headers()
                self.wfile.write(OPENAPI_YAML.encode("utf-8"))
            elif self.path.startswith("/api/items"):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"items": [{"id": 1, "name": "Widget"}]}).encode("utf-8"))
            else:
                self.send_response(404)
                self.end_headers()

        def do_POST(self) -> None:
            if self.path == "/api/items":
                self.send_response(201)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"id": 2, "created": True}).encode("utf-8"))
            else:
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


def test_openapi_postman_and_browser_network_discovery(
    client: TestClient,
    local_api_site: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ALLOW_LOCAL_TARGETS", True)

    create_resp = client.post(
        "/api/v1/projects",
        json={
            "name": "API Discovery Project",
            "base_url": local_api_site,
            "api_base_url": local_api_site,
            "allowed_domains": ["127.0.0.1"],
            "environment_type": "staging",
        },
    )
    assert create_resp.status_code == 201
    project_id = create_resp.json()["id"]

    try:
        # 1. OpenAPI YAML import via swagger_url
        oa_resp = client.post(
            f"/api/v1/projects/{project_id}/backend/discover/openapi",
            json={"swagger_url": f"{local_api_site}/openapi.yaml"},
        )
        assert oa_resp.status_code == 200
        oa_body = oa_resp.json()
        assert oa_body["source"] == "openapi"
        assert oa_body["endpoints_discovered"] == 3

        by_key = {(e["method"], e["path"]): e for e in oa_body["endpoints"]}
        assert by_key[("GET", "/users")]["auth_required"] is False
        assert by_key[("POST", "/users")]["auth_required"] is True
        assert by_key[("POST", "/users")]["request_schema"]["body"]["properties"]["email"]["type"] == "string"
        assert by_key[("DELETE", "/users/{id}")]["is_destructive"] is True

        # 2. Postman collection import
        pm_resp = client.post(
            f"/api/v1/projects/{project_id}/backend/discover/postman",
            json={"collection_json": POSTMAN_COLLECTION},
        )
        assert pm_resp.status_code == 200
        pm_body = pm_resp.json()
        assert pm_body["endpoints_discovered"] == 1
        order_ep = pm_body["endpoints"][0]
        assert order_ep["method"] == "POST"
        assert order_ep["path"] == "/api/orders"
        assert order_ep["auth_required"] is True
        assert order_ep["headers_template"]["Authorization"] == "***REDACTED***"
        assert order_ep["request_schema"]["body"]["properties"]["sku"]["type"] == "string"

        # 3. Browser network request capture
        net_resp = client.post(
            f"/api/v1/projects/{project_id}/backend/discover/browser-network",
            json={"max_depth": 0, "max_pages": 5, "timeout_ms": 10000},
        )
        assert net_resp.status_code == 200
        net_body = net_resp.json()
        assert net_body["source"] == "browser_network"
        assert net_body["endpoints_discovered"] == 2
        net_by_method = {e["method"]: e for e in net_body["endpoints"]}
        assert net_by_method["GET"]["path"] == "/api/items"
        assert net_by_method["POST"]["auth_required"] is True
        assert net_by_method["POST"]["headers_template"]["authorization"] == "***REDACTED***"

        # The same capture as a background job.
        monkeypatch.setattr("app.api.jobs.api_capture_job_task.delay", lambda *_: SimpleNamespace(id="capture"))

        def capture(**options) -> dict:
            job = client.post(f"/api/v1/projects/{project_id}/jobs/capture-apis", json={"max_depth": 0, **options})
            assert job.status_code == 202 and job.json()["job_type"] == "api_capture", job.text
            return job.json()

        def captured() -> int:
            return len(client.get(f"/api/v1/projects/{project_id}/backend/endpoints?source=browser_network").json())

        job = capture()
        assert capture()["id"] == job["id"]  # a second click does not start it twice
        assert jobs_worker.execute_api_capture_job_sync(job["id"])["endpoints_discovered"] == 2
        done = client.get(f"/api/v1/jobs/{job['id']}").json()
        assert (done["status"], done["progress_percent"], done["current_step"]) == ("completed", 100, "Found 2 API(s)")

        # A website that cannot be opened is an error, and the endpoints found before stay.
        failed = jobs_worker.execute_api_capture_job_sync(capture(start_url="http://127.0.0.1:9/")["id"])
        assert failed["status"] == "failed" and "could not be opened" in failed["error"]
        cancelled = capture(max_pages=3)
        assert client.post(f"/api/v1/jobs/{cancelled['id']}/cancel").json()["status"] == "cancelled"
        assert jobs_worker.execute_api_capture_job_sync(cancelled["id"])["skipped"] is True
        assert captured() == 2

        # 4. Filterable GET /endpoints from MySQL
        all_resp = client.get(f"/api/v1/projects/{project_id}/backend/endpoints")
        assert all_resp.status_code == 200
        assert len(all_resp.json()) == 6

        post_only = client.get(f"/api/v1/projects/{project_id}/backend/endpoints?method=POST")
        assert post_only.status_code == 200
        assert len(post_only.json()) == 3
    finally:
        client.delete(f"/api/v1/projects/{project_id}")
