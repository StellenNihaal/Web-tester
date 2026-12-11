import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.automation.browser_engine import BrowserEngine
from app.config import settings
from app.workers import jobs_worker

PAGES = {
    "/": """
        <html>
          <head><title>Home Page</title><meta name="description" content="Test Home"></head>
          <body>
            <nav>
              <a href="/about">About</a>
              <a href="/login">Login</a>
              <a href="https://external.example.com/out">External</a>
            </nav>
            <button id="cta-btn" type="button">Get Started</button>
          </body>
        </html>
    """,
    "/about": """
        <html>
          <head><title>About Us</title></head>
          <body>
            <h1>About</h1>
            <a href="/contact">Contact</a>
          </body>
        </html>
    """,
    "/login": """
        <html>
          <head><title>Sign In</title></head>
          <body>
            <form id="login-form" action="/login" method="post">
              <input type="email" name="email" placeholder="Email" required />
              <input type="password" name="password" placeholder="Password" required />
              <button type="submit">Sign In</button>
            </form>
          </body>
        </html>
    """,
    "/contact": """
        <html>
          <head><title>Contact</title></head>
          <body>
            <form id="contact-form" method="post">
              <textarea name="message"></textarea>
              <button type="submit">Send</button>
            </form>
          </body>
        </html>
    """,
}


@pytest.fixture(scope="module")
def local_test_site():
    received_requests: list[tuple[str, str]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            received_requests.append(("GET", self.path))
            html = PAGES.get(self.path)
            if html is None:
                self.send_response(404)
                self.end_headers()
                self.wfile.write(b"Not Found")
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html.encode("utf-8"))

        def do_POST(self) -> None:
            received_requests.append(("POST", self.path))
            self.send_response(200)
            self.end_headers()

        def log_message(self, format, *args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}", received_requests
    finally:
        server.shutdown()
        server.server_close()


def test_browser_engine_rejects_unsupported_browser() -> None:
    with pytest.raises(ValueError):
        BrowserEngine(browser_type="firefox")


def test_browser_engine_lifecycle() -> None:
    with BrowserEngine(browser_type="chromium", headless=True) as engine:
        ctx = engine.new_context(viewport_width=1024, viewport_height=768)
        page = engine.new_page(ctx)
        page.set_content("<h1>Engine OK</h1>")
        assert page.locator("h1").text_content() == "Engine OK"
        engine.close_context(ctx)


def test_frontend_discovery_end_to_end(
    client: TestClient,
    local_test_site: tuple[str, list[tuple[str, str]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base_url, received_requests = local_test_site
    monkeypatch.setattr(settings, "ALLOW_LOCAL_TARGETS", True)

    create_resp = client.post(
        "/api/v1/projects",
        json={
            "name": "Authorized Local Site",
            "base_url": base_url,
            "allowed_domains": ["127.0.0.1"],
            "environment_type": "staging",
        },
    )
    assert create_resp.status_code == 201
    project_id = create_resp.json()["id"]

    try:
        dispatched: list[int] = []
        monkeypatch.setattr(
            "app.api.jobs.crawl_website_job_task.delay",
            lambda job_id: (dispatched.append(job_id), SimpleNamespace(id=f"crawl-{job_id}"))[1],
        )

        discover_resp = client.post(
            f"/api/v1/projects/{project_id}/frontend/discover",
            json={
                "max_depth": 2,
                "max_pages": 10,
                "timeout_ms": 10000,
                "browser": "chromium",
                "viewport_width": 1280,
                "viewport_height": 720,
            },
        )
        assert discover_resp.status_code == 202
        assert discover_resp.headers.get("Deprecation") == "true"
        job_id = discover_resp.json()["id"]
        assert dispatched == [job_id]

        jobs_worker.execute_crawl_job_sync(job_id)

        result_resp = client.get(f"/api/v1/jobs/{job_id}/result")
        assert result_resp.status_code == 200
        result_body = result_resp.json()
        assert result_body["job"]["status"] == "completed"
        assert result_body["job"]["result_reference"]["pages_discovered"] == 4
        pages = result_body["data"]["pages"]
        assert len(pages) == 4

        by_route = {p["route_path"]: p for p in pages}
        assert set(by_route.keys()) == {"/", "/about", "/login", "/contact"}

        # Verify external link was NOT crawled
        assert all("external.example.com" not in p["url"] for p in pages)

        # Verify DOM inspection on /login
        login_page = by_route["/login"]
        assert login_page["title"] == "Sign In"
        assert login_page["requires_auth"] is True
        forms = login_page["interactive_elements"]["forms"]
        assert len(forms) == 1
        field_types = [f["type"] for f in forms[0]["fields"]]
        assert "email" in field_types
        assert "password" in field_types
        buttons = login_page["interactive_elements"]["buttons"]
        assert any(b["text"] == "Sign In" for b in buttons)

        # Verify zero POST requests (forms must never be submitted during discovery)
        assert all(method == "GET" for method, _ in received_requests)

        # Verify persisted in MySQL via GET endpoint
        list_resp = client.get(f"/api/v1/projects/{project_id}/frontend/pages")
        assert list_resp.status_code == 200
        assert len(list_resp.json()) == 4
    finally:
        client.delete(f"/api/v1/projects/{project_id}")
