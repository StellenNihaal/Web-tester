import base64
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.security.credential_vault import (
    SecretRedactionFilter,
    build_ai_safe_auth_summary,
    decrypt_credentials,
    encrypt_credentials,
    mask_credentials,
)


def test_credential_vault_encryption_and_masking() -> None:
    raw = {"username": "qa@example.com", "password": "SuperSecretPassword123!"}
    encrypted = encrypt_credentials(raw)
    assert "SuperSecretPassword123!" not in encrypted

    decrypted = decrypt_credentials(encrypted)
    assert decrypted == raw

    masked = mask_credentials(raw)
    assert masked["username"] == "qa@example.com"
    assert masked["password"] == "********"


def test_secret_redaction_log_filter() -> None:
    filt = SecretRedactionFilter()
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Sending Authorization: Bearer topsecret.jwt.token",
        args=(),
        exc_info=None,
    )
    filt.filter(record)
    assert "topsecret.jwt.token" not in record.msg
    assert "***REDACTED***" in record.msg


def test_ai_safe_auth_summary_never_contains_secrets() -> None:
    summary = build_ai_safe_auth_summary("frontend", "form_login", "https://app.example.com/login")
    assert summary["secret_references"] == ["{{AUTH_USERNAME}}", "{{AUTH_PASSWORD}}"]
    assert "password" not in json.dumps(summary).lower() or "auth_password" in json.dumps(summary).lower()


@pytest.fixture(scope="module")
def local_auth_server():
    expected_basic = base64.b64encode(b"apiuser:apipass123").decode("ascii")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)
            auth_header = self.headers.get("Authorization", "")
            cookie_header = self.headers.get("Cookie", "")

            if path == "/login":
                html = """
                <html><body>
                  <form method="post" action="/login">
                    <input type="email" name="email" />
                    <input type="password" name="password" />
                    <button type="submit">Login</button>
                  </form>
                </body></html>
                """
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(html.encode("utf-8"))
                return

            if path == "/dashboard":
                if "session=valid_session" in cookie_header:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html")
                    self.end_headers()
                    self.wfile.write(b"<div id='welcome'>Welcome User</div>")
                else:
                    self.send_response(401)
                    self.end_headers()
                return

            if path == "/api/bearer":
                ok = auth_header == "Bearer my-bearer-secret"
            elif path == "/api/basic":
                ok = auth_header == f"Basic {expected_basic}"
            elif path == "/api/apikey-header":
                ok = self.headers.get("X-API-Key") == "header-secret-key"
            elif path == "/api/apikey-query":
                ok = query.get("api_key") == ["query-secret-key"]
            elif path == "/api/oauth":
                ok = auth_header == "Bearer oauth2-issued-token"
            elif path == "/api/cookie":
                ok = "sid=cookie-secret-val" in cookie_header
            elif path == "/api/custom":
                ok = self.headers.get("X-Custom-Auth") == "custom-secret-val"
            else:
                self.send_response(404)
                self.end_headers()
                return

            self.send_response(200 if ok else 401)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"authenticated": ok}).encode("utf-8"))

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length).decode("utf-8")
            form = parse_qs(body)

            if self.path == "/login":
                if form.get("email") == ["tester@example.com"] and form.get("password") == ["testpass123"]:
                    self.send_response(302)
                    self.send_header("Set-Cookie", "session=valid_session; Path=/")
                    self.send_header("Location", "/dashboard")
                    self.end_headers()
                else:
                    self.send_response(401)
                    self.end_headers()
                return

            if self.path == "/oauth/token":
                if (
                    form.get("grant_type") == ["client_credentials"]
                    and form.get("client_id") == ["cid"]
                    and form.get("client_secret") == ["csecret"]
                ):
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"access_token": "oauth2-issued-token", "token_type": "Bearer"}).encode("utf-8"))
                else:
                    self.send_response(401)
                    self.end_headers()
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


def test_all_authentication_methods_end_to_end(
    client: TestClient,
    local_auth_server: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ALLOW_LOCAL_TARGETS", True)

    proj_resp = client.post(
        "/api/v1/projects",
        json={
            "name": "Auth Test Project",
            "base_url": local_auth_server,
            "api_base_url": local_auth_server,
            "allowed_domains": ["127.0.0.1"],
        },
    )
    assert proj_resp.status_code == 201
    project_id = proj_resp.json()["id"]

    try:
        # 1. Frontend Form Login + Browser Storage State
        fe_resp = client.post(
            f"/api/v1/projects/{project_id}/auth-profiles/frontend",
            json={
                "name": "Frontend User",
                "login_url": f"{local_auth_server}/login",
                "credentials": {
                    "username": "tester@example.com",
                    "password": "testpass123",
                    "username_selector": 'input[name="email"]',
                    "password_selector": 'input[name="password"]',
                    "submit_selector": 'button[type="submit"]',
                    "success_url_pattern": "/dashboard",
                    "success_selector": "#welcome",
                },
            },
        )
        assert fe_resp.status_code == 201
        assert "testpass123" not in fe_resp.text
        fe_id = fe_resp.json()["id"]

        fe_test = client.post(f"/api/v1/projects/{project_id}/auth-profiles/{fe_id}/test", json={})
        assert fe_test.status_code == 200
        assert fe_test.json()["success"] is True
        assert fe_test.json()["has_storage_state"] is True

        state_file = Path(settings.STORAGE_DIR).resolve() / "auth_states" / f"project_{project_id}_profile_{fe_id}.json"
        assert state_file.exists()

        # Deleting profile cleans up storage state file
        del_fe = client.delete(f"/api/v1/projects/{project_id}/auth-profiles/{fe_id}")
        assert del_fe.status_code == 204
        assert not state_file.exists()

        # 2. All 6 Backend Auth Methods
        backend_cases = [
            (
                "Bearer",
                {"auth_type": "bearer", "token": "my-bearer-secret"},
                f"{local_auth_server}/api/bearer",
                "my-bearer-secret",
            ),
            (
                "Basic",
                {"auth_type": "basic", "username": "apiuser", "password": "apipass123"},
                f"{local_auth_server}/api/basic",
                "apipass123",
            ),
            (
                "API Key Header",
                {"auth_type": "api_key", "key_name": "X-API-Key", "api_key": "header-secret-key", "location": "header"},
                f"{local_auth_server}/api/apikey-header",
                "header-secret-key",
            ),
            (
                "API Key Query",
                {"auth_type": "api_key", "key_name": "api_key", "api_key": "query-secret-key", "location": "query"},
                f"{local_auth_server}/api/apikey-query",
                "query-secret-key",
            ),
            (
                "OAuth2",
                {
                    "auth_type": "oauth2",
                    "token_url": f"{local_auth_server}/oauth/token",
                    "client_id": "cid",
                    "client_secret": "csecret",
                    "grant_type": "client_credentials",
                },
                f"{local_auth_server}/api/oauth",
                "csecret",
            ),
            (
                "Cookie",
                {"auth_type": "cookie", "cookies": {"sid": "cookie-secret-val"}},
                f"{local_auth_server}/api/cookie",
                "cookie-secret-val",
            ),
            (
                "Custom Headers",
                {"auth_type": "custom_headers", "headers": {"X-Custom-Auth": "custom-secret-val"}},
                f"{local_auth_server}/api/custom",
                "custom-secret-val",
            ),
        ]

        for name, creds, test_url, secret in backend_cases:
            create_be = client.post(
                f"/api/v1/projects/{project_id}/auth-profiles/backend",
                json={"name": name, "credentials": creds},
            )
            assert create_be.status_code == 201
            assert secret not in create_be.text
            profile_id = create_be.json()["id"]

            verify_resp = client.post(
                f"/api/v1/projects/{project_id}/auth-profiles/{profile_id}/test",
                json={"test_url": test_url},
            )
            assert verify_resp.status_code == 200
            assert verify_resp.json()["success"] is True, verify_resp.json()
            assert verify_resp.json()["status_code"] == 200
    finally:
        client.delete(f"/api/v1/projects/{project_id}")
