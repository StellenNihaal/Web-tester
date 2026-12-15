import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urljoin

from playwright.sync_api import BrowserContext, Page
from sqlalchemy.orm import Session

from app.automation.browser_engine import (
    BrowserConfig,
    BrowserContextManager,
    BrowserManager,
    PageManager,
)
from app.automation.evidence_collector import EvidenceCollector
from app.automation.telemetry import (
    TelemetryCollector,
    correlate_js_errors_with_api_requests,
    evaluate_js_error_impact,
)
from app.automation.playwright_services import (
    ActionExecutor,
    AssertionEngine,
    BlockedTestError,
    ErrorClassifier,
    ExecutionRecoveryService,
    InfrastructureTestError,
    LocatorService,
    NavigationService,
)
from app.config import settings
from app.database.base import utc_now
from app.models.auth_profile import AuthProfile
from app.models.execution import TestResult, TestRun
from app.models.project import Project
from app.models.test_case import TestCase
from app.security.credential_vault import decrypt_credentials
from app.security.execution_policy import ExecutionLimits, enforce_test_execution_policy
from app.security.redaction import redact_sensitive_data, redact_url
from app.services.report_generator import ReportGeneratorService

logger = logging.getLogger(__name__)

_IMPORTANT_SCREENSHOT_ACTIONS = frozenset(
    {"navigate", "click", "fill", "select", "check", "uncheck", "press", "check_responsive"}
)
_MAX_STEP_SCREENSHOTS = 12

# Backward-compatible re-exports for existing callers/tests
_navigate_with_retries = NavigationService.navigate
_resolve_locator = LocatorService.resolve_locator
_prepare_actionable_locator = LocatorService.prepare_actionable_locator


_SENSITIVE_MASK_FN_JS = """(root) => {
    const selectors = [
        'input[type="password"]',
        'input[autocomplete="current-password"]',
        'input[autocomplete="new-password"]',
        'input[autocomplete="one-time-code"]',
        'input[autocomplete^="cc-"]',
        'input[name*="password" i]',
        'input[name*="secret" i]',
        'input[name*="token" i]',
        'input[name*="api_key" i]',
        'input[name*="apikey" i]',
        'input[name*="api-key" i]',
        'input[name*="access_key" i]',
        'input[name*="accesskey" i]',
        'input[name*="access-key" i]',
        'input[id*="password" i]',
        'input[id*="secret" i]',
        'input[id*="token" i]',
        'input[id*="api_key" i]',
        'input[id*="apikey" i]',
        'input[id*="api-key" i]',
        'input[id*="access_key" i]',
        'input[id*="accesskey" i]',
        'input[id*="access-key" i]',
        'input[placeholder*="password" i]',
        'input[placeholder*="token" i]',
        'input[placeholder*="secret" i]',
        'input[placeholder*="api key" i]',
        'input[placeholder*="access key" i]',
        'input[aria-label*="password" i]',
        'input[aria-label*="token" i]',
        'input[aria-label*="secret" i]',
        'input[aria-label*="api key" i]',
        'input[aria-label*="access key" i]',
        'textarea[name*="password" i]',
        'textarea[name*="secret" i]',
        'textarea[name*="token" i]',
        'textarea[name*="api_key" i]',
        'textarea[name*="apikey" i]',
        'textarea[name*="access_key" i]',
        'textarea[name*="accesskey" i]',
        'textarea[name*="key" i]',
        'textarea[id*="password" i]',
        'textarea[id*="secret" i]',
        'textarea[id*="token" i]',
        'textarea[id*="api_key" i]',
        'textarea[id*="access_key" i]',
        'textarea[placeholder*="secret" i]',
        'textarea[placeholder*="token" i]',
        'textarea[placeholder*="api key" i]',
        'textarea[placeholder*="access key" i]',
        'textarea[aria-label*="secret" i]',
        'textarea[aria-label*="token" i]',
        '[contenteditable="true"][data-sensitive]',
        '[contenteditable="true"][aria-label*="password" i]',
        '[contenteditable="true"][aria-label*="secret" i]',
        '[contenteditable="true"][aria-label*="token" i]',
        '[contenteditable="true"][aria-label*="api key" i]',
        '[contenteditable="true"][aria-label*="access key" i]',
        '[contenteditable="true"][id*="secret" i]',
        '[contenteditable="true"][id*="token" i]',
        '[contenteditable="true"][id*="api_key" i]',
        '[contenteditable="true"][id*="access_key" i]',
        '[contenteditable=""][data-sensitive]',
        '[contenteditable="plaintext-only"][data-sensitive]'
    ];
    const selectorStr = selectors.join(',');
    const scope = (root && typeof root.querySelectorAll === 'function') ? root : document;
    const applyVisualMask = (el) => {
        if (!el || el.nodeType !== 1) return;
        if (el.dataset && el.dataset.wtMasked === '1') return;
        const tag = (el.tagName || '').toUpperCase();
        if (tag === 'INPUT' || tag === 'TEXTAREA' || el.isContentEditable) {
            el.style.setProperty('-webkit-text-security', 'disc', 'important');
            el.style.webkitTextSecurity = 'disc';
            if (el.dataset) el.dataset.wtMasked = '1';
        }
    };
    if (scope !== document && typeof scope.matches === 'function' && scope.matches(selectorStr)) {
        applyVisualMask(scope);
    }
    scope.querySelectorAll(selectorStr).forEach(applyVisualMask);
}"""

_SENSITIVE_MASK_INIT_JS = f"""(() => {{
    const applyMask = {_SENSITIVE_MASK_FN_JS};
    applyMask(document);
    if (window.__wtSensitiveMaskInstalled) return;
    window.__wtSensitiveMaskInstalled = true;
    const installObserver = () => {{
        if (window.__wtSensitiveMaskObserver) return;
        const observer = new MutationObserver((mutations) => {{
            const pendingNodes = new Set();
            for (const m of mutations) {{
                if (m.type === 'childList') {{
                    for (const node of m.addedNodes) {{
                        if (node && node.nodeType === 1) pendingNodes.add(node);
                    }}
                }} else if (m.type === 'attributes' && m.target && m.target.nodeType === 1) {{
                    pendingNodes.add(m.target);
                }}
            }}
            pendingNodes.forEach((node) => applyMask(node));
        }});
        observer.observe(document, {{
            childList: true,
            subtree: true,
            attributes: true,
            attributeFilter: ['type', 'name', 'id', 'placeholder', 'aria-label', 'autocomplete', 'contenteditable', 'data-sensitive'],
        }});
        window.__wtSensitiveMaskObserver = observer;
    }};
    if (document.readyState !== 'loading') {{
        installObserver();
    }} else {{
        document.addEventListener('DOMContentLoaded', () => {{
            applyMask(document);
            installObserver();
        }}, {{ once: true }});
    }}
    document.addEventListener('focusin', (ev) => {{
        if (ev && ev.target && ev.target.nodeType === 1) applyMask(ev.target);
    }}, true);
}})();"""


def _mask_sensitive_inputs(page: Page) -> None:
    """Mask sensitive input, textarea, and contenteditable fields without mutating form submission."""
    try:
        page.evaluate(_SENSITIVE_MASK_INIT_JS)
    except Exception:
        pass


def _is_sensitive_test_session(
    definition: dict[str, Any],
    secret_map: dict[str, str],
    storage_state_path: str | None,
) -> bool:
    """Detect whether a test session handles credentials, auth state, or sensitive inputs."""
    if secret_map or storage_state_path:
        return True
    for step in definition.get("steps") or []:
        if not isinstance(step, dict):
            continue
        val = str(step.get("value") or "")
        sel = str(step.get("selector") or "").lower()
        if "{{AUTH_" in val:
            return True
        if any(k in sel for k in ("password", "secret", "token", "api_key", "access_key")):
            return True
    return False


def _format_step_label(step: dict[str, Any]) -> str:
    """Build a concise, secret-free action label for overlays and screenshot names."""
    action = str(step.get("action") or "step")
    if action == "navigate":
        return f"Navigate: {step.get('url') or '/'}"
    if action == "check_responsive":
        return f"Responsive: {step.get('viewport_width') or 375}x{step.get('viewport_height') or 667}"
    selector = step.get("selector")
    if selector:
        return f"{action.replace('_', ' ').title()}: {str(selector)[:60]}"
    target = step.get("expected_text") or step.get("expected_pattern") or step.get("url") or ""
    if target and action not in ("fill", "press"):
        return f"{action.replace('_', ' ').title()}: {str(target)[:60]}"
    return action.replace("_", " ").title()


def _show_visual_indicator(
    page: Page,
    label: str,
    *,
    selector: str | None = None,
    is_click: bool = False,
) -> None:
    """Render an optional action badge and click/highlight indicator for recorded videos."""
    cx: float | None = None
    cy: float | None = None
    box_rect: dict[str, float] | None = None

    if selector:
        try:
            box = page.locator(selector).first.bounding_box(timeout=1500)
            if box:
                box_rect = box
                cx = box["x"] + box["width"] / 2.0
                cy = box["y"] + box["height"] / 2.0
                if is_click:
                    page.mouse.move(cx, cy)
        except Exception:
            pass

    try:
        page.evaluate(
            """([text, rect, x, y, showRipple]) => {
                let badge = document.getElementById('__wt_action_badge');
                if (!badge) {
                    badge = document.createElement('div');
                    badge.id = '__wt_action_badge';
                    Object.assign(badge.style, {
                        position: 'fixed',
                        top: '14px',
                        right: '14px',
                        zIndex: '2147483647',
                        background: 'rgba(15, 23, 42, 0.88)',
                        color: '#f8fafc',
                        padding: '8px 14px',
                        borderRadius: '8px',
                        fontFamily: 'system-ui, -apple-system, sans-serif',
                        fontSize: '13px',
                        fontWeight: '600',
                        boxShadow: '0 4px 14px rgba(0,0,0,0.25)',
                        pointerEvents: 'none',
                        border: '1px solid rgba(59,130,246,0.6)',
                    });
                    document.body && document.body.appendChild(badge);
                }
                badge.textContent = text;

                const oldRing = document.getElementById('__wt_click_ring');
                if (oldRing) oldRing.remove();
                const oldBox = document.getElementById('__wt_highlight_box');
                if (oldBox) oldBox.remove();

                if (rect && document.body) {
                    const hl = document.createElement('div');
                    hl.id = '__wt_highlight_box';
                    Object.assign(hl.style, {
                        position: 'fixed',
                        left: `${rect.x}px`,
                        top: `${rect.y}px`,
                        width: `${rect.width}px`,
                        height: `${rect.height}px`,
                        border: '2px solid #2563eb',
                        background: 'rgba(37, 99, 235, 0.12)',
                        borderRadius: '4px',
                        zIndex: '2147483646',
                        pointerEvents: 'none',
                    });
                    document.body.appendChild(hl);
                }

                if (showRipple && x !== null && y !== null && document.body) {
                    const ring = document.createElement('div');
                    ring.id = '__wt_click_ring';
                    Object.assign(ring.style, {
                        position: 'fixed',
                        left: `${x - 16}px`,
                        top: `${y - 16}px`,
                        width: '32px',
                        height: '32px',
                        borderRadius: '9999px',
                        border: '3px solid #ef4444',
                        background: 'rgba(239, 68, 68, 0.22)',
                        zIndex: '2147483647',
                        pointerEvents: 'none',
                    });
                    document.body.appendChild(ring);
                }
            }""",
            [label, box_rect, cx, cy, is_click],
        )
        page.wait_for_timeout(180)
    except Exception:
        pass


FRONTEND_ACTION_REGISTRY: dict[str, Callable[[Page, dict[str, Any], dict[str, Any]], None]] = {
    "navigate": ActionExecutor.navigate,
    "click": ActionExecutor.click,
    "double_click": ActionExecutor.double_click,
    "fill": ActionExecutor.fill,
    "type": ActionExecutor.type_text,
    "clear": ActionExecutor.clear,
    "select": ActionExecutor.select,
    "select_option": ActionExecutor.select,
    "check": ActionExecutor.check,
    "uncheck": ActionExecutor.uncheck,
    "hover": ActionExecutor.hover,
    "focus": ActionExecutor.focus,
    "press": ActionExecutor.press,
    "scroll": ActionExecutor.scroll,
    "wait_for_selector": ActionExecutor.wait_for_selector,
    "wait_for_element": ActionExecutor.wait_for_selector,
    "wait_for_url": ActionExecutor.wait_for_url,
    "wait_for_text": ActionExecutor.wait_for_text,
    "upload_file": ActionExecutor.upload_file,
    "download_file": ActionExecutor.download_file,
    "handle_dialog": ActionExecutor.handle_dialog,
    "handle_popup": ActionExecutor.handle_popup,
    "switch_frame": ActionExecutor.switch_frame,
    "screenshot": ActionExecutor.screenshot,
    "assert_visible": AssertionEngine.assert_visible,
    "assert_hidden": AssertionEngine.assert_hidden,
    "assert_text": AssertionEngine.assert_text,
    "assert_url": AssertionEngine.assert_url,
    "assert_title": AssertionEngine.assert_title,
    "assert_enabled": AssertionEngine.assert_enabled,
    "assert_disabled": AssertionEngine.assert_disabled,
    "assert_checked": AssertionEngine.assert_checked,
    "assert_attribute": AssertionEngine.assert_attribute,
    "assert_element_count": AssertionEngine.assert_element_count,
    "assert_http_response": AssertionEngine.assert_http_response,
    "check_responsive": ActionExecutor.check_responsive,
}


class FrontendExecutor:
    """Executes approved frontend test cases in isolated Playwright browser contexts."""

    def __init__(self, db: Session, limits: ExecutionLimits | None = None) -> None:
        self.db = db
        self.limits = limits or ExecutionLimits()
        self.evidence = EvidenceCollector(db)

    def execute_run(
        self,
        test_run: TestRun,
        project: Project,
        test_cases: list[TestCase],
        *,
        auth_profile: AuthProfile | None = None,
        confirm_destructive: bool = False,
        allow_local: bool = False,
        browser_config: BrowserConfig | None = None,
        finalize_run: bool = True,
    ) -> TestRun:
        enforce_test_execution_policy(
            project, test_cases, confirm_destructive=confirm_destructive
        )

        secret_map: dict[str, str] = {}
        storage_state_path: str | None = None
        if auth_profile is not None:
            creds = decrypt_credentials(auth_profile.encrypted_credentials)
            if "username" in creds:
                secret_map["{{AUTH_USERNAME}}"] = str(creds["username"])
            if "password" in creds:
                secret_map["{{AUTH_PASSWORD}}"] = str(creds["password"])
            if auth_profile.storage_state_path and Path(auth_profile.storage_state_path).exists():
                storage_state_path = auth_profile.storage_state_path

        test_run.status = "running"
        test_run.started_at = test_run.started_at or utc_now()
        if finalize_run or not test_run.total_tests:
            test_run.total_tests = len(test_cases)
        self.db.commit()

        passed = 0
        failed = 0
        errors = 0

        browser_type = (browser_config.browser_type if browser_config else None) or (test_run.browser or "chromium")
        launch_timeout = getattr(self.limits, "browser_launch_timeout_ms", settings.BROWSER_LAUNCH_TIMEOUT_MS)
        nav_timeout = getattr(self.limits, "navigation_timeout_ms", settings.NAVIGATION_TIMEOUT_MS)
        elem_timeout = getattr(self.limits, "element_timeout_ms", self.limits.step_timeout_ms)

        browser_manager = BrowserManager(
            browser_type=browser_type,
            headless=browser_config.headless if browser_config else True,
            default_timeout_ms=elem_timeout,
            launch_timeout_ms=launch_timeout,
            navigation_timeout_ms=nav_timeout,
        )

        with browser_manager:
            for tc in test_cases:
                ExecutionRecoveryService.recover_browser_if_needed(browser_manager)
                result_status = self._execute_single_test(
                    browser_manager=browser_manager,
                    test_run=test_run,
                    project=project,
                    test_case=tc,
                    secret_map=secret_map,
                    storage_state_path=storage_state_path,
                    allow_local=allow_local,
                    base_config=browser_config,
                )
                if result_status == "passed":
                    passed += 1
                elif result_status == "failed":
                    failed += 1
                else:
                    errors += 1

        if finalize_run:
            test_run.passed_tests = passed
            test_run.failed_tests = failed
            test_run.error_tests = errors
            test_run.status = "completed"
            test_run.finished_at = utc_now()
            self.db.commit()
            self.db.refresh(test_run)
            ReportGeneratorService(self.db).generate_for_run(test_run)
        else:
            self.db.commit()
            self.db.refresh(test_run)
        return test_run

    @staticmethod
    def _capture_forensic_snapshot(
        page: Page | None,
        *,
        failed_action: str | None,
        failed_selector: str | None,
        error_desc: str | None = None,
        error_code: str | None = None,
        failure_category: str | None = None,
        original_exception: str | None = None,
        retry_log: list[dict[str, Any]],
        viewport: dict[str, int],
    ) -> dict[str, Any]:
        page_url = None
        page_title = None
        dom_snapshot = None
        if page is not None:
            try:
                page_url = page.url
            except Exception:
                pass
            try:
                page_title = page.title()
            except Exception:
                pass
            try:
                dom_snapshot = page.evaluate(
                    "() => (document.documentElement ? document.documentElement.outerHTML.slice(0, 8000) : '')"
                )
            except Exception:
                pass
        return {
            "page_url": page_url,
            "page_title": page_title,
            "failed_action": failed_action,
            "failed_selector": failed_selector,
            "error_code": error_code,
            "failure_category": failure_category,
            "original_exception": original_exception,
            "error_message": error_desc,
            "viewport": viewport,
            "retry_history": retry_log,
            "dom_snapshot": dom_snapshot,
        }

    def _execute_single_test(
        self,
        *,
        browser_manager: BrowserManager,
        test_run: TestRun,
        project: Project,
        test_case: TestCase,
        secret_map: dict[str, str],
        storage_state_path: str | None,
        allow_local: bool,
        base_config: BrowserConfig | None = None,
    ) -> str:
        t0 = time.monotonic()
        telemetry = TelemetryCollector(
            allowed_domains=project.allowed_domains,
            test_case_id=test_case.id,
        )
        console_errors = telemetry.console_errors
        network_errors = telemetry.network_errors
        retry_log: list[dict[str, Any]] = []
        page_crashed = False
        # Read by the AssertionError handler, so they must exist before any step can fail.
        steps_succeeded = False
        post_run_check_failed = False

        definition = test_case.structured_definition or {}
        tc_viewport = definition.get("viewport") if isinstance(definition.get("viewport"), dict) else {}
        tmp_dir = Path(tempfile.mkdtemp(prefix="pw_run_"))
        rec_width = int(
            tc_viewport.get("width")
            or (base_config.viewport_width if base_config else None)
            or test_run.viewport_width
            or settings.VIDEO_RECORDING_WIDTH
        )
        rec_height = int(
            tc_viewport.get("height")
            or (base_config.viewport_height if base_config else None)
            or test_run.viewport_height
            or settings.VIDEO_RECORDING_HEIGHT
        )

        nav_timeout = getattr(self.limits, "navigation_timeout_ms", settings.NAVIGATION_TIMEOUT_MS)
        elem_timeout = getattr(self.limits, "element_timeout_ms", self.limits.step_timeout_ms)
        action_timeout = getattr(self.limits, "action_timeout_ms", elem_timeout)
        assert_timeout = getattr(self.limits, "assertion_timeout_ms", elem_timeout)
        max_step_retries = min(2, getattr(self.limits, "max_transient_step_retries", settings.MAX_TRANSIENT_STEP_RETRIES))
        test_timeout_s = getattr(self.limits, "test_timeout_s", settings.TEST_TIMEOUT_S)

        is_sensitive_session = _is_sensitive_test_session(definition, secret_map, storage_state_path)
        want_video = base_config.record_video if base_config else True
        if is_sensitive_session and settings.DISABLE_VIDEO_FOR_SENSITIVE_SESSIONS:
            want_video = False
        want_trace_snapshots = (
            False
            if is_sensitive_session
            else (
                base_config.trace_snapshots
                if base_config
                else settings.TRACE_CAPTURE_SNAPSHOTS
            )
        )

        effective_config = BrowserConfig(
            browser_type=browser_manager.browser_type,
            headless=browser_manager.headless,
            viewport_width=rec_width,
            viewport_height=rec_height,
            device_scale_factor=float(tc_viewport.get("device_scale_factor") or (base_config.device_scale_factor if base_config else 1.0)),
            is_mobile=bool(tc_viewport.get("is_mobile", base_config.is_mobile if base_config else False)),
            locale=base_config.locale if base_config else None,
            timezone_id=base_config.timezone_id if base_config else None,
            user_agent=base_config.user_agent if base_config else None,
            ignore_https_errors=base_config.ignore_https_errors if base_config else False,
            record_screenshots=base_config.record_screenshots if base_config else True,
            record_video=want_video,
            record_trace=base_config.record_trace if base_config else True,
            trace_snapshots=want_trace_snapshots,
            launch_timeout_ms=browser_manager.launch_timeout_ms,
            navigation_timeout_ms=nav_timeout,
            element_timeout_ms=elem_timeout,
            action_timeout_ms=action_timeout,
            assertion_timeout_ms=assert_timeout,
        )

        ctx_mgr = BrowserContextManager(browser_manager)
        context: BrowserContext | None = None
        page: Page | None = None
        video_obj = None
        trace_tmp: Path | None = tmp_dir / "trace.zip"

        result_status = "passed"
        error_desc: str | None = None
        actual_result = "All assertions passed."
        screenshot_bytes: bytes | None = None
        step_screenshots: list[tuple[str, bytes]] = []
        current_action: str | None = "navigate"
        current_selector: str | None = None
        forensic_snapshot: dict[str, Any] | None = None

        def _on_page_crash() -> None:
            nonlocal page_crashed
            page_crashed = True

        try:
            try:
                context = ctx_mgr.open_isolated_context(
                    effective_config,
                    video_dir=tmp_dir,
                    storage_state=storage_state_path,
                )
                try:
                    context.add_init_script(_SENSITIVE_MASK_INIT_JS)
                except Exception:
                    pass
                page = PageManager.create_page(
                    context,
                    console_errors=console_errors,
                    network_errors=network_errors,
                    on_crash=_on_page_crash,
                    telemetry=telemetry,
                )
                requests_log: list[dict[str, Any]] = []
                responses_log: list[dict[str, Any]] = []
                healing_log: list[dict[str, Any]] = []
                downloads_log: list[dict[str, Any]] = []
                dialogs_log: list[dict[str, Any]] = []
                popups_log: list[dict[str, Any]] = []

                def _on_request(req) -> None:
                    rtype = req.resource_type or ""
                    if rtype not in ("document", "xhr", "fetch") or len(requests_log) >= 30:
                        return
                    try:
                        hdrs = redact_sensitive_data(dict(req.headers))
                    except Exception:
                        hdrs = {}
                    post_body = None
                    try:
                        if req.post_data:
                            post_body = redact_sensitive_data(req.post_data[:1000])
                    except Exception:
                        post_body = None
                    requests_log.append(
                        {
                            "request_id": telemetry.get_request_id(req),
                            "method": req.method,
                            "url": redact_url(req.url),
                            "resource_type": rtype,
                            "headers": hdrs,
                            "body": post_body,
                            "timestamp": utc_now().isoformat(),
                            "_ts": time.monotonic(),
                        }
                    )

                def _on_response(resp) -> None:
                    rtype = ""
                    req_method = ""
                    req_id: str | None = None
                    try:
                        rtype = resp.request.resource_type or ""
                        req_method = resp.request.method or ""
                        req_id = telemetry.get_request_id(resp.request)
                    except Exception:
                        rtype = ""
                    if rtype in ("document", "xhr", "fetch") and len(responses_log) < 30:
                        try:
                            ct = resp.headers.get("content-type")
                            resp_hdrs = redact_sensitive_data(dict(resp.headers))
                        except Exception:
                            ct = None
                            resp_hdrs = {}
                        responses_log.append(
                            {
                                "request_id": req_id,
                                "method": req_method,
                                "url": redact_url(resp.url),
                                "status": resp.status,
                                "resource_type": rtype,
                                "content_type": ct,
                                "headers": resp_hdrs,
                                "timestamp": utc_now().isoformat(),
                                "_ts": time.monotonic(),
                            }
                        )

                page.on("request", _on_request)
                page.on("response", _on_response)
                video_obj = page.video

                start_url = definition.get("start_url") or definition.get("target_route") or "/"
                full_start = urljoin(project.base_url.rstrip("/") + "/", start_url.lstrip("/"))
                current_selector = full_start

                exec_ctx = {
                    "base_url": project.base_url,
                    "allowed_domains": project.allowed_domains,
                    "allow_local": allow_local,
                    "timeout_ms": elem_timeout,
                    "element_timeout_ms": elem_timeout,
                    "action_timeout_ms": action_timeout,
                    "assertion_timeout_ms": assert_timeout,
                    "navigation_timeout_ms": nav_timeout,
                    "max_navigation_retries": getattr(self.limits, "max_navigation_retries", settings.MAX_NAVIGATION_RETRIES),
                    "secret_map": secret_map,
                    "retry_log": retry_log,
                    "responses_log": responses_log,
                    "healing_log": healing_log,
                    "downloads_log": downloads_log,
                    "dialogs_log": dialogs_log,
                    "popups_log": popups_log,
                    "step_screenshots": step_screenshots,
                    "active_frame": None,
                }

                navigation_ms = 0
                step_timings: list[dict[str, Any]] = []
                steps_list = definition.get("steps", [])
                first_step_navigates = bool(steps_list and steps_list[0].get("action") == "navigate")
                if not first_step_navigates:
                    t_nav = time.monotonic()
                    NavigationService.navigate(
                        page,
                        full_start,
                        exec_ctx,
                        wait_until=str(definition.get("wait_until") or "domcontentloaded"),
                        ready_selector=definition.get("ready_selector"),
                        ready_check=definition.get("ready_check"),
                        retry_log=retry_log,
                    )
                    navigation_ms = int((time.monotonic() - t_nav) * 1000)
                    if settings.ENABLE_VISUAL_INDICATORS:
                        _show_visual_indicator(page, f"Open: {start_url}")
                    if effective_config.record_screenshots and settings.CAPTURE_STEP_SCREENSHOTS:
                        try:
                            step_screenshots.append(("step_00_initial", page.screenshot(full_page=False)))
                        except Exception:
                            pass

                for idx, step in enumerate(steps_list, start=1):
                    if (time.monotonic() - t0) > test_timeout_s:
                        raise BlockedTestError(
                            f"Overall test timeout ({test_timeout_s}s) exceeded before step {idx}."
                        )
                    if page_crashed:
                        raise InfrastructureTestError("Page crashed unexpectedly during test execution.")

                    action = step.get("action")
                    current_action = str(action) if action else None
                    current_selector = (
                        step.get("selector")
                        or step.get("role")
                        or step.get("label")
                        or step.get("text")
                        or step.get("url")
                    )
                    handler = FRONTEND_ACTION_REGISTRY.get(action)
                    if handler is None:
                        raise ValueError(f"Unsupported action '{action}' in controlled registry.")
                    if settings.ENABLE_VISUAL_INDICATORS:
                        _show_visual_indicator(
                            page,
                            f"Step {idx}: {_format_step_label(step)}",
                            selector=step.get("selector"),
                            is_click=(action == "click"),
                        )

                    t_step = time.monotonic()
                    ExecutionRecoveryService.run_step_with_recovery(
                        page,
                        idx,
                        step,
                        handler,
                        exec_ctx,
                        retry_log,
                        max_step_retries,
                    )
                    step_timings.append(
                        {
                            "step": idx,
                            "action": action,
                            "duration_ms": int((time.monotonic() - t_step) * 1000),
                        }
                    )

                    if (
                        effective_config.record_screenshots
                        and settings.CAPTURE_STEP_SCREENSHOTS
                        and action in _IMPORTANT_SCREENSHOT_ACTIONS
                        and len(step_screenshots) < _MAX_STEP_SCREENSHOTS
                    ):
                        try:
                            _mask_sensitive_inputs(page)
                            step_screenshots.append(
                                (f"step_{idx:02d}_{action}", page.screenshot(full_page=False))
                            )
                        except Exception:
                            pass

                checks = definition.get("checks") or {}
                steps_succeeded = True
                strict_console = bool(checks.get("fail_on_console_error", True))
                correlate_js_errors_with_api_requests(
                    console_errors,
                    requests_log,
                    responses_log,
                    network_errors,
                    allowed_domains=project.allowed_domains,
                )
                try:
                    AssertionEngine.verify_post_run_checks(checks, console_errors, network_errors)
                except AssertionError:
                    post_run_check_failed = True
                    raise

                if effective_config.record_screenshots:
                    _mask_sensitive_inputs(page)
                    screenshot_bytes = page.screenshot(full_page=True)

                first_party_js = [
                    e
                    for e in console_errors
                    if isinstance(e, dict)
                    and e.get("source") == "first_party"
                    and e.get("relevance") == "blocking_app_error"
                ]
                if first_party_js and not strict_console:
                    js_impact = evaluate_js_error_impact(
                        console_errors,
                        network_errors,
                        steps_succeeded=True,
                        has_functional_failure=False,
                    )
                    forensic_snapshot = {
                        "page_url": page.url,
                        "viewport": {"width": rec_width, "height": rec_height},
                        "execution_state": "COMPLETED",
                        "functional_outcome": "PASSED_WITH_WARNINGS",
                        "bug_classification": js_impact["classification"],
                        "failure_category": js_impact["classification"],
                        "js_impact": js_impact,
                        "retry_history": retry_log,
                        "self_healing": healing_log,
                        "downloads": downloads_log,
                        "dialogs": dialogs_log,
                        "popups": popups_log,
                        "captured_responses": responses_log,
                    }
                    actual_result = (
                        "All functional assertions passed with uncorroborated JavaScript warnings."
                    )
                elif retry_log or healing_log or downloads_log or dialogs_log or popups_log or responses_log:
                    forensic_snapshot = {
                        "page_url": page.url,
                        "viewport": {"width": rec_width, "height": rec_height},
                        "execution_state": "COMPLETED",
                        "functional_outcome": "PASSED",
                        "bug_classification": None,
                        "retry_history": retry_log,
                        "self_healing": healing_log,
                        "downloads": downloads_log,
                        "dialogs": dialogs_log,
                        "popups": popups_log,
                        "captured_responses": responses_log,
                    }
            except AssertionError as exc:
                classified = ErrorClassifier.classify(exc)
                result_status = "failed"
                error_desc = str(exc)
                actual_result = str(exc)
                correlate_js_errors_with_api_requests(
                    console_errors,
                    requests_log,
                    responses_log,
                    network_errors,
                    allowed_domains=project.allowed_domains,
                )
                is_console_only_failure = (
                    classified.code == "application_javascript_error" and post_run_check_failed
                )
                js_impact = evaluate_js_error_impact(
                    console_errors,
                    network_errors,
                    steps_succeeded=steps_succeeded,
                    has_functional_failure=not is_console_only_failure,
                )
                forensic_snapshot = self._capture_forensic_snapshot(
                    page,
                    failed_action=current_action,
                    failed_selector=str(current_selector) if current_selector else None,
                    error_desc=error_desc,
                    error_code=classified.code,
                    failure_category=(
                        "INCONCLUSIVE"
                        if (is_console_only_failure and js_impact["classification"] == "INCONCLUSIVE")
                        else classified.category
                    ),
                    original_exception=classified.original_type,
                    retry_log=retry_log,
                    viewport={"width": rec_width, "height": rec_height},
                )
                forensic_snapshot["js_impact"] = js_impact
                forensic_snapshot["execution_state"] = "COMPLETED"
                forensic_snapshot["functional_outcome"] = "FAILED"
                forensic_snapshot["bug_classification"] = (
                    "INCONCLUSIVE"
                    if (is_console_only_failure and js_impact["classification"] == "INCONCLUSIVE")
                    else ("CONFIRMED_BUG" if js_impact["classification"] == "CONFIRMED_BUG" else "POTENTIAL_BUG")
                )
                if exec_ctx.get("element_diagnostics"):
                    forensic_snapshot["element_diagnostics"] = exec_ctx["element_diagnostics"]
                if page is not None and effective_config.record_screenshots:
                    try:
                        _mask_sensitive_inputs(page)
                        screenshot_bytes = page.screenshot(full_page=True)
                    except Exception:
                        pass
            except Exception as exc:
                classified = ErrorClassifier.classify(exc)
                result_status = "failed" if classified.category == "FAILED" else "error"
                error_desc = str(exc)
                actual_result = str(exc) if classified.category == "FAILED" else f"Execution error: {exc}"
                forensic_snapshot = self._capture_forensic_snapshot(
                    page,
                    failed_action=current_action,
                    failed_selector=str(current_selector) if current_selector else None,
                    error_desc=error_desc,
                    error_code=classified.code,
                    failure_category=classified.category,
                    original_exception=classified.original_type,
                    retry_log=retry_log,
                    viewport={"width": rec_width, "height": rec_height},
                )
                forensic_snapshot["execution_state"] = (
                    "EXECUTION_ERROR" if classified.category == "INFRASTRUCTURE_ERROR" else "COMPLETED"
                )
                forensic_snapshot["functional_outcome"] = (
                    "FAILED" if result_status == "failed" else "INCONCLUSIVE"
                )
                forensic_snapshot["bug_classification"] = (
                    "TEST_DEFINITION_ERROR"
                    if classified.code == "test_definition_error"
                    else classified.category
                )
                if exec_ctx.get("element_diagnostics"):
                    forensic_snapshot["element_diagnostics"] = exec_ctx["element_diagnostics"]
                if page is not None and effective_config.record_screenshots:
                    try:
                        _mask_sensitive_inputs(page)
                        screenshot_bytes = page.screenshot(full_page=True)
                    except Exception:
                        pass

            duration_ms = int((time.monotonic() - t0) * 1000)
        finally:
            PageManager.close_page(page)
            trace_tmp = ctx_mgr.finalize_and_close(
                context,
                trace_path=trace_tmp if effective_config.record_trace else None,
            )

        try:
            correlate_js_errors_with_api_requests(
                console_errors,
                requests_log,
                responses_log,
                network_errors,
                allowed_domains=project.allowed_domains,
            )
            cleaned_requests = [
                {k: v for k, v in r.items() if k != "_ts"} for r in requests_log
            ]
            cleaned_responses = [
                {k: v for k, v in r.items() if k != "_ts"} for r in responses_log
            ]
            if forensic_snapshot is None and (console_errors or network_errors or step_timings or navigation_ms):
                forensic_snapshot = {}
            if forensic_snapshot is not None:
                if cleaned_responses and "captured_responses" not in forensic_snapshot:
                    forensic_snapshot["captured_responses"] = cleaned_responses
                forensic_snapshot["evidence_protection"] = {
                    "protected_auth_run": is_sensitive_session,
                    "trace_snapshots_enabled": effective_config.trace_snapshots,
                    "video_recording_enabled": effective_config.record_video,
                    "sensitive_inputs_masked": True,
                    "binary_artifacts_redacted": False,
                }
                forensic_snapshot["timing_breakdown"] = {
                    "navigation_ms": navigation_ms,
                    "steps_ms": sum(s["duration_ms"] for s in step_timings),
                    "step_timings": step_timings,
                }
            redacted_req_payload = (
                redact_sensitive_data(
                    {
                        "primary_request": cleaned_requests[0],
                        "captured_requests": cleaned_requests,
                    }
                )
                if cleaned_requests
                else None
            )
            redacted_console = redact_sensitive_data(console_errors) if console_errors else None
            redacted_network = redact_sensitive_data(network_errors) if network_errors else None
            redacted_snapshot = redact_sensitive_data(forensic_snapshot) if forensic_snapshot is not None else None
            redacted_error_desc = str(redact_sensitive_data(error_desc)) if error_desc is not None else None
            redacted_actual = str(redact_sensitive_data(actual_result)) if actual_result is not None else None
            result_row = TestResult(
                test_run_id=test_run.id,
                test_case_id=test_case.id,
                status=result_status,
                duration_ms=duration_ms,
                actual_result=redacted_actual,
                error_description=redacted_error_desc,
                console_errors=redacted_console,
                network_errors=redacted_network,
                redacted_request=redacted_req_payload,
                response_snapshot=redacted_snapshot,
            )
            try:
                self.db.add(result_row)
                self.db.commit()
                self.db.refresh(result_row)
            except Exception:
                self.db.rollback()
                logger.exception("Failed persisting TestResult for test_case_id=%s", test_case.id)
                return "error"

            artifact_errors: list[str] = []
            for step_label, step_png in step_screenshots:
                try:
                    self.evidence.save_screenshot(result_row, step_png, label=step_label)
                except Exception as art_exc:
                    artifact_errors.append(f"step_screenshot({step_label}): {art_exc}")
            if screenshot_bytes is not None:
                final_label = "final" if result_status == "passed" else "failure"
                try:
                    self.evidence.save_screenshot(result_row, screenshot_bytes, label=final_label)
                except Exception as art_exc:
                    artifact_errors.append(f"screenshot({final_label}): {art_exc}")
            if trace_tmp is not None and trace_tmp.exists():
                try:
                    self.evidence.save_trace(result_row, trace_tmp)
                except Exception as art_exc:
                    artifact_errors.append(f"trace: {art_exc}")
            if video_obj is not None:
                try:
                    v_path = Path(video_obj.path())
                    self.evidence.save_video(result_row, v_path)
                except Exception as art_exc:
                    artifact_errors.append(f"video: {art_exc}")
                    logger.warning("Could not save video artifact for result %s", result_row.id, exc_info=True)

            if artifact_errors:
                snap = dict(result_row.response_snapshot or {})
                snap["artifact_errors"] = artifact_errors
                result_row.response_snapshot = snap

            try:
                self.db.commit()
            except Exception:
                self.db.rollback()
                logger.warning("Failed committing artifact metadata for result %s", result_row.id, exc_info=True)

            logger.info(
                "playwright_test_completed project_id=%s execution_id=%s test_case_id=%s "
                "browser=%s status=%s duration_ms=%s retry_count=%s error_category=%s worker_pid=%s page_url=%s",
                project.id,
                test_run.id,
                test_case.id,
                effective_config.browser_type,
                result_status,
                duration_ms,
                len(retry_log),
                (forensic_snapshot or {}).get("error_code") or "none",
                os.getpid(),
                (forensic_snapshot or {}).get("page_url") or start_url,
            )
        finally:
            self.evidence.cleanup_temp_dir(tmp_dir)

        return result_status
