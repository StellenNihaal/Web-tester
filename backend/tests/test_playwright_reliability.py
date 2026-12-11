import http.server
import socketserver
import threading
from types import SimpleNamespace

import pytest
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright

from app.automation.frontend_executor import (
    BlockedTestError,
    _navigate_with_retries,
    _prepare_actionable_locator,
    _resolve_locator,
)


def _start_local_server():
    class Handler(http.server.BaseHTTPRequestHandler):
        nav_attempts = 0

        def log_message(self, format, *args):
            return

        def do_GET(self):
            if self.path == "/flaky":
                Handler.nav_attempts += 1
                if Handler.nav_attempts == 1:
                    self.send_response(503)
                    self.end_headers()
                    self.wfile.write(b"Service Unavailable")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<html><body><h1>Recovered Page</h1></body></html>")
                return

            if self.path == "/unauthorized":
                self.send_response(401)
                self.end_headers()
                self.wfile.write(b"Unauthorized")
                return

            if self.path == "/iframe-host":
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(
                    b"<html><body><nav><a href='/'>Home</a></nav>"
                    b"<button id='mobile-menu-btn-eng' style='display:none'>Menu</button>"
                    b"<iframe src='/iframe-child'></iframe></body></html>"
                )
                return

            if self.path == "/iframe-child":
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(
                    b"<html><body><button data-testid='inside-frame-btn'>Inside Frame</button></body></html>"
                )
                return

            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(
                b"<html><body>"
                b"<label for='email'>Work Email</label><input id='email' placeholder='you@example.com' />"
                b"<button role='button'>Continue</button>"
                b"<button data-testid='submit-tid'>Save</button>"
                b"</body></html>"
            )

    server = socketserver.TCPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port, Handler


def test_navigation_http_errors_and_transient_retry() -> None:
    server, port, _ = _start_local_server()
    base = f"http://127.0.0.1:{port}"
    ctx = {
        "allowed_domains": ["127.0.0.1"],
        "allow_local": True,
        "navigation_timeout_ms": 10000,
        "max_navigation_retries": 2,
    }
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()

            # 401 should immediately raise BlockedTestError (not treated as success)
            with pytest.raises(BlockedTestError, match="HTTP 401"):
                _navigate_with_retries(page, f"{base}/unauthorized", ctx, retry_log=[])

            # Transient timeout simulation via monkeypatched page.goto succeeds on retry
            calls = {"n": 0}
            orig_goto = page.goto

            def flaky_goto(url, **kwargs):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise PlaywrightTimeoutError("Timeout 15000ms exceeded")
                return orig_goto(url, **kwargs)

            page.goto = flaky_goto
            retry_log: list[dict] = []
            _navigate_with_retries(page, f"{base}/ok", ctx, retry_log=retry_log)
            assert calls["n"] == 2
            assert len(retry_log) == 1
            assert retry_log[0]["retry_outcome"] == "succeeded"

            browser.close()
    finally:
        server.shutdown()
        server.server_close()


def test_locator_priority_iframe_fallback_and_viewport_awareness() -> None:
    server, port, _ = _start_local_server()
    base = f"http://127.0.0.1:{port}"
    ctx = {"element_timeout_ms": 5000, "timeout_ms": 5000}
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1920, "height": 1080})
            page.goto(f"{base}/ok", wait_until="domcontentloaded")

            # Role, Label, Placeholder, TestID priority
            loc_role, desc_role = _resolve_locator(page, {"role": "button", "name": "Continue"}, ctx)
            assert desc_role == "role=button" and loc_role.is_visible()

            loc_lbl, desc_lbl = _resolve_locator(page, {"label": "Work Email"}, ctx)
            assert desc_lbl == "label=Work Email" and loc_lbl.is_visible()

            loc_ph, desc_ph = _resolve_locator(page, {"placeholder": "you@example.com"}, ctx)
            assert desc_ph == "placeholder=you@example.com" and loc_ph.is_visible()

            loc_tid, desc_tid = _resolve_locator(page, {"test_id": "submit-tid"}, ctx)
            assert desc_tid == "test_id=submit-tid" and loc_tid.is_visible()

            # Iframe fallback + desktop-hidden mobile selector detection
            page.goto(f"{base}/iframe-host", wait_until="domcontentloaded")
            page.wait_for_timeout(300)
            iframe_loc, iframe_desc = _resolve_locator(page, {"test_id": "inside-frame-btn"}, ctx)
            assert "(iframe)" in iframe_desc
            assert iframe_loc.is_visible()

            with pytest.raises(BlockedTestError, match="Viewport mismatch"):
                _prepare_actionable_locator(
                    page, {"selector": "#mobile-menu-btn-eng"}, ctx, require_enabled=False
                )

            browser.close()
    finally:
        server.shutdown()
        server.server_close()
