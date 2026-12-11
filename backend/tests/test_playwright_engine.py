import http.server
import socketserver
import tempfile
import threading
import time
from pathlib import Path

import pytest
from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError

from app.automation.browser_engine import (
    BrowserConfig,
    BrowserContextManager,
    BrowserManager,
    PageManager,
)
from app.automation.playwright_services import (
    BlockedTestError,
    ErrorClassifier,
    ExecutionRecoveryService,
    InfrastructureTestError,
    NavigationService,
)


def _start_engine_test_server():
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            if self.path == "/analytics-poll":
                # Simulate continuous background analytics / tracking connection
                time.sleep(8)
                try:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"{}")
                except Exception:
                    pass
                return

            if self.path == "/slow-document":
                time.sleep(3)
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html")
                    self.end_headers()
                    self.wfile.write(b"<html><body>Slow</body></html>")
                except Exception:
                    pass
                return

            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(
                b"<html><head><title>Engine Ready</title></head><body>"
                b"<h1 data-testid='ready'>Dashboard Ready</h1>"
                b"<script>fetch('/analytics-poll').catch(() => {});</script>"
                b"</body></html>"
            )

    class ThreadedServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True

    server = ThreadedServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


def test_browser_manager_validation_and_launch_failure() -> None:
    with pytest.raises(ValueError, match="Unsupported browser"):
        BrowserManager(browser_type="ie11")

    with pytest.raises(ValueError, match="unlimited timeouts are disallowed"):
        BrowserManager(launch_timeout_ms=0)

    mgr = BrowserManager(browser_type="chromium", launch_timeout_ms=30000)
    # Simulate launch failure via monkeypatched playwright launcher
    class BrokenLauncher:
        def launch(self, **kwargs):
            raise PlaywrightError("Executable doesn't exist at /missing/chromium")

    class FakePlaywright:
        chromium = BrokenLauncher()
        def stop(self):
            pass

    mgr._playwright = FakePlaywright()  # type: ignore[assignment]
    with pytest.raises(PlaywrightError, match="Executable doesn't exist"):
        mgr.start()
    assert mgr.is_healthy() is False
    mgr._playwright = None


def test_context_page_cleanup_crash_recovery_and_no_leaks() -> None:
    tmp_dir = Path(tempfile.mkdtemp(prefix="pw_engine_test_"))
    mgr = BrowserManager(browser_type="chromium", headless=True, launch_timeout_ms=30000)
    try:
        mgr.start()
        assert mgr.is_healthy() is True

        ctx_mgr = BrowserContextManager(mgr)
        cfg = BrowserConfig.mobile_preset(locale="en-US", timezone_id="UTC", ignore_https_errors=True)
        ctx = ctx_mgr.open_isolated_context(cfg, video_dir=tmp_dir)
        assert mgr.active_context_count == 1

        console_errs: list[str] = []
        net_errs: list[dict] = []
        page = PageManager.create_page(ctx, console_errors=console_errs, network_errors=net_errs)
        page.set_content("<html><body><p>Isolated</p></body></html>")
        video_obj = page.video

        PageManager.close_page(page)
        assert page.is_closed() is True

        trace_file = tmp_dir / "trace.zip"
        saved_trace = ctx_mgr.finalize_and_close(ctx, trace_path=trace_file)
        assert mgr.active_context_count == 0
        assert saved_trace is not None and saved_trace.exists()
        assert video_obj is not None and Path(video_obj.path()).exists()

        # Simulate browser crash/disconnect and verify recovery
        assert mgr.browser is not None
        mgr.browser.close()
        assert mgr.is_healthy() is False
        recovered = ExecutionRecoveryService.recover_browser_if_needed(mgr)
        assert recovered is True
        assert mgr.is_healthy() is True
    finally:
        mgr.close()
        assert mgr.active_context_count == 0
        import shutil
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_navigation_domcontentloaded_resilience_and_timeout() -> None:
    server, port = _start_engine_test_server()
    base = f"http://127.0.0.1:{port}"
    mgr = BrowserManager(browser_type="chromium", headless=True)
    try:
        mgr.start()
        ctx = mgr.new_context()
        page = ctx.new_page()

        # 1. Continuous analytics polling (8s) does NOT block domcontentloaded + ready_selector
        nav_ctx = {
            "allowed_domains": ["127.0.0.1"],
            "allow_local": True,
            "navigation_timeout_ms": 5000,
            "element_timeout_ms": 5000,
            "max_navigation_retries": 0,
        }
        NavigationService.navigate(
            page,
            f"{base}/ready",
            nav_ctx,
            wait_until="domcontentloaded",
            ready_selector="[data-testid='ready']",
        )
        assert "Engine Ready" in page.title()

        # 2. Navigation timeout raises BlockedTestError cleanly
        slow_ctx = {
            "allowed_domains": ["127.0.0.1"],
            "allow_local": True,
            "navigation_timeout_ms": 500,
            "element_timeout_ms": 500,
            "max_navigation_retries": 0,
        }
        with pytest.raises(BlockedTestError, match="Timeout"):
            NavigationService.navigate(page, f"{base}/slow-document", slow_ctx)

        mgr.close_context(ctx)
    finally:
        mgr.close()
        server.shutdown()
        server.server_close()


def test_error_classifier_covers_all_required_exceptions() -> None:
    cases = [
        (BlockedTestError("Element '#missing' does not exist in DOM on 'https://example.com' within 15000ms."), "BLOCKED", "element_not_found", True),
        (BlockedTestError("Element '#contact-form' exists in DOM but is not visible on 'https://example.com' within 15000ms."), "BLOCKED", "element_hidden", False),
        (BlockedTestError("Element '#submit' is visible but disabled."), "BLOCKED", "element_disabled", False),
        (BlockedTestError("Element '#cta' is visible but covered by 'div#sticky-header'."), "BLOCKED", "element_covered", False),
        (PlaywrightError("strict mode violation: locator('button') resolved to 3 elements"), "BLOCKED", "multiple_matching_elements", False),
        (PlaywrightTimeoutError("Page.goto: Timeout 45000ms exceeded"), "BLOCKED", "navigation_timeout", True),
        (BlockedTestError("Navigation to 'https://example.com/admin' blocked with HTTP 401 (authentication/authorization required)."), "BLOCKED", "authentication_required", False),
        (BlockedTestError("CAPTCHA / reCAPTCHA intervention required on '/login'."), "BLOCKED", "captcha_intervention_required", False),
        (PlaywrightError("net::ERR_NAME_NOT_RESOLVED"), "BLOCKED", "network_failure", False),
        (PlaywrightError("Target page, context or browser has been closed"), "INFRASTRUCTURE_ERROR", "browser_infrastructure_failure", False),
        (PlaywrightError("Browser disconnected unexpectedly"), "INFRASTRUCTURE_ERROR", "browser_infrastructure_failure", False),
        (InfrastructureTestError("Page crashed"), "INFRASTRUCTURE_ERROR", "browser_infrastructure_failure", False),
        (KeyboardInterrupt("worker stopped"), "INFRASTRUCTURE_ERROR", "browser_infrastructure_failure", False),
        (AssertionError("Console errors detected: ['TypeError']"), "FAILED", "application_javascript_error", False),
        (BlockedTestError("Third-party resource failure on analytics.google.com"), "BLOCKED", "third_party_resource_failure", False),
        (ValueError("Unsupported action 'eval_js' in controlled registry."), "BLOCKED", "test_definition_error", False),
        (RuntimeError("Unexpected runtime anomaly during step"), "INCONCLUSIVE", "inconclusive_error", False),
        (KeyError("missing_response_field"), "INCONCLUSIVE", "inconclusive_error", False),
    ]
    for exc, expected_cat, expected_code, expected_transient in cases:
        res = ErrorClassifier.classify(exc)
        assert res.category == expected_cat
        assert res.code == expected_code
        assert res.is_transient is expected_transient


def test_report_classification_does_not_convert_all_errors_to_blocked() -> None:
    from types import SimpleNamespace
    from app.services.report_generator import ReportGeneratorService

    inconclusive_res = SimpleNamespace(
        status="error",
        error_description="Unexpected runtime anomaly",
        actual_result="Execution error: Unexpected runtime anomaly",
        response_snapshot={"failure_category": "INCONCLUSIVE", "error_code": "inconclusive_error"},
        bug_report=None,
    )
    infra_res = SimpleNamespace(
        status="error",
        error_description="Browser disconnected unexpectedly",
        actual_result="Execution error: Browser disconnected unexpectedly",
        response_snapshot={"failure_category": "INFRASTRUCTURE_ERROR", "error_code": "browser_infrastructure_failure"},
        bug_report=None,
    )
    assert ReportGeneratorService.classify_result_category(inconclusive_res, has_confirmed_bug=False) == "INCONCLUSIVE"
    assert ReportGeneratorService._map_result_status("error", "INCONCLUSIVE") == "inconclusive"
    assert ReportGeneratorService.classify_result_category(infra_res, has_confirmed_bug=False) == "INFRASTRUCTURE_ERROR"
    assert ReportGeneratorService._map_result_status("error", "INFRASTRUCTURE_ERROR") == "error"
