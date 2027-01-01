import logging
import os
import re
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from playwright.sync_api import BrowserContext, Page
from sqlalchemy.orm import Session

from app.automation.auth_manager import AuthManager
from app.automation.browser_engine import (
    BrowserConfig,
    BrowserContextManager,
    BrowserManager,
    PageManager,
)
from app.automation.browser_scenario import (
    ASSERT_PAGE_STATUS,
    ASSERT_ROUTE,
    BrowserScenario,
    BrowserScenarioError,
    compile_browser_scenario,
    resolve_route,
)
from app.automation.check_strength import CheckStrength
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
from app.automation.required_fields import EXPECTS_REFUSAL_RE
from app.automation.confirm_dialogs import close_late_messages, close_leftover_message
from app.automation.setting_fields import remembered_fields
from app.automation.step_review import (
    SHORT_TIMEOUT_MS,
    StepProblem,
    can_carry_on,
    click_note,
    field_lost_text,
    is_minor,
    page_mark,
)
from app.config import settings
from app.database.base import utc_now
from app.models.auth_profile import AuthProfile
from app.models.discovery import DiscoveredPage
from app.models.execution import TestResult, TestRun
from app.models.project import Project
from app.models.test_case import TestCase
from app.security.credential_vault import decrypt_credentials
from app.security.execution_policy import ExecutionLimits, enforce_test_execution_policy
from app.security.redaction import redact_sensitive_data, redact_url
from app.services import live_view
from app.services.job_lifecycle import complete_run
from app.services.report_generator import ReportGeneratorService
from app.services.result_review import (
    EMPTY_CHECKS,
    ResultReviewer,
    outcome_of_empty_checks,
    page_facts,
    reviewed_outcome,
    worth_asking,
)

logger = logging.getLogger(__name__)

_IMPORTANT_SCREENSHOT_ACTIONS = frozenset(
    {"navigate", "click", "fill", "select", "check", "uncheck", "toggle", "press", "check_responsive"}
)
_MAX_STEP_SCREENSHOTS = 12
# Steps that click or type: a late "Saved!" message still on the page would cover what they act on.
_ACTS_ON_PAGE = frozenset(
    {"click", "double_click", "fill", "type", "clear", "toggle", "check", "uncheck", "select", "select_option",
     "restore_value", "press", "hover", "upload_file"}
)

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


def _may_record_video(
    definition: dict[str, Any],
    secret_map: dict[str, str],
    storage_state_path: str | None,
) -> bool:
    """Whether a video can only show test data: a made-up password in a masked field is fine, real credentials are not."""
    without_test_passwords = [
        step
        for step in definition.get("steps") or []
        if not (
            isinstance(step, dict)
            and "password" in str(step.get("selector") or "").lower()
            and "{{AUTH_" not in str(step.get("value") or "")
        )
    ]
    return not _is_sensitive_test_session({"steps": without_test_passwords}, secret_map, storage_state_path)


_SEARCH_FIELD_RE = re.compile(r"search|filter|find|query", re.I)
_PASSIVE_ACTIONS = frozenset(
    {"fill", "type", "hover", "focus", "scroll", "screenshot", "wait_for_selector", "wait_for_text", "check_responsive"}
    | {"assert_visible", "assert_hidden", "assert_text", "assert_url", "assert_title", "assert_enabled"}
    | {"assert_disabled", "assert_checked", "assert_attribute", "assert_element_count", "assert_http_response"}
    | {"assert_value"}
)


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
                    // The label is generated content, so a check of the page's text never finds it.
                    const sheet = new CSSStyleSheet();
                    sheet.replaceSync('#__wt_action_badge::after { content: attr(data-label); }');
                    document.adoptedStyleSheets = [...document.adoptedStyleSheets, sheet];
                }
                badge.dataset.label = text;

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


_SHOW_MESSAGE_JS = """([texts, label]) => {
    // The message can be far from the button (an error next to a field at the top of a long form).
    const where = '[role="alert"], .invalid-feedback, .error, .error-message, .text-danger, [class*="text-red"], '
        + '[class*="text-error"], .alert, .toast, .swal2-html-container, .swal2-title';
    const el = [...document.querySelectorAll(where)].find(
        (e) => e.getClientRects().length && texts.includes((e.innerText || '').trim().replace(/\\s+/g, ' ')));
    const badge = document.getElementById('__wt_action_badge');
    if (badge) badge.dataset.label = label;
    document.getElementById('__wt_highlight_box')?.remove();
    document.getElementById('__wt_click_ring')?.remove();
    if (!el || !document.body) return false;
    el.scrollIntoView({ block: 'center', inline: 'nearest' });
    const r = el.getBoundingClientRect();
    const hl = document.createElement('div');
    hl.id = '__wt_highlight_box';
    Object.assign(hl.style, {
        position: 'fixed', left: `${r.x - 6}px`, top: `${r.y - 6}px`, width: `${r.width + 12}px`,
        height: `${r.height + 12}px`, border: '3px solid #f59e0b', background: 'rgba(245, 158, 11, 0.12)',
        borderRadius: '6px', zIndex: '2147483646', pointerEvents: 'none',
    });
    document.body.appendChild(hl);
    return true;
}"""


_MARK_PROBLEM_JS = """([el, label]) => {
    // A red box around the element where the test went wrong, or a red bar when it is not on the page.
    // The label is generated content, so a later check of the page's text never finds it.
    document.querySelectorAll('.__wt_problem').forEach((n) => n.remove());
    if (!document.body) return false;
    const sheet = new CSSStyleSheet();
    sheet.replaceSync('.__wt_problem::after { content: attr(data-label); display: block; position: absolute; left: 0; '
        + 'top: 100%; margin-top: 4px; background: #dc2626; color: #fff; font: 600 13px system-ui, sans-serif; '
        + 'padding: 5px 9px; border-radius: 6px; white-space: normal; width: max-content; max-width: 520px; }');
    document.adoptedStyleSheets = [...document.adoptedStyleSheets, sheet];
    const mark = document.createElement('div');
    mark.className = '__wt_problem';
    mark.dataset.label = label;
    let found = false;
    if (el && el.getClientRects().length) {
        el.scrollIntoView({ block: 'center', inline: 'nearest' });
        const r = el.getBoundingClientRect();
        Object.assign(mark.style, { position: 'absolute', left: `${r.left + scrollX - 6}px`, top: `${r.top + scrollY - 6}px`,
            width: `${r.width + 12}px`, height: `${r.height + 12}px`, border: '4px solid #dc2626',
            background: 'rgba(220, 38, 38, 0.10)', borderRadius: '6px' });
        found = true;
    } else {
        Object.assign(mark.style, { position: 'fixed', left: '50%', top: '12px', transform: 'translateX(-50%)', width: '0',
            height: '0' });
    }
    Object.assign(mark.style, { zIndex: '2147483647', pointerEvents: 'none' });
    document.body.appendChild(mark);
    return found;
}"""


def _mark_problem(page: Page, selector: Any, text: str) -> None:
    """Show where the test went wrong, for the picture of the problem and the video."""
    label = "Problem here: " + " ".join(str(text).split())[:180]
    element = None
    if selector:
        try:
            element = page.locator(str(selector)).first.element_handle(timeout=1000)
        except Exception:  # not on the page: the red bar says so
            element = None
    try:
        page.evaluate(_MARK_PROBLEM_JS, [element, label])
    except Exception:
        pass


def _unmark_problem(page: Page) -> None:
    try:
        page.evaluate("() => document.querySelectorAll('.__wt_problem').forEach((n) => n.remove())")
    except Exception:
        pass


def _show_page_message(page: Page, messages: list[str]) -> bool:
    """Bring the website's answer to a click into view and name it, so that the video shows it."""
    label = "Website says: " + " · ".join(messages)[:160]
    try:
        return bool(page.evaluate(_SHOW_MESSAGE_JS, [messages, label]))
    except Exception:  # only the video is poorer without it
        return False


def mark_page_load_errors(console_errors: list[Any], load_windows: list[list[float | None]]) -> None:
    """Mark each script error that came while a page was opening, before the test did anything on it.

    Such an error comes on every visit (a broken script of the page), so it does not fail a test of a form or a
    button that worked; the result names it. A test that only opens pages has no window closed and keeps it.
    """
    closed = [(start, end) for start, end in load_windows if end is not None]
    for error in console_errors:
        if isinstance(error, dict) and isinstance(error.get("_ts"), float):
            error["on_page_load"] = any(start <= error["_ts"] < end for start, end in closed)


def _short_js(errors: list[dict[str, Any]]) -> str:
    return str(errors[0].get("message") or "script error")[:160]


def _is_check(step: dict[str, Any] | None) -> bool:
    return str((step or {}).get("action") or "").startswith(("assert_", "wait_for_"))


def _hold(page: Page | None, ms: int) -> float:
    """Stand still so that a person can follow the video. Returns the seconds used."""
    if page is None or ms <= 0 or page.url == "about:blank":
        return 0.0
    started = time.monotonic()
    try:
        page.wait_for_timeout(ms)
    except Exception:  # the page was closed or crashed; the next step reports that
        pass
    return time.monotonic() - started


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
    "toggle": ActionExecutor.toggle,
    "restore_value": ActionExecutor.restore_value,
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
    "assert_value": AssertionEngine.assert_value,
    "assert_attribute": AssertionEngine.assert_attribute,
    "assert_element_count": AssertionEngine.assert_element_count,
    "assert_http_response": AssertionEngine.assert_http_response,
    "check_responsive": ActionExecutor.check_responsive,
    ASSERT_ROUTE: AssertionEngine.assert_route,
    ASSERT_PAGE_STATUS: AssertionEngine.assert_page_status,
}


def _opens_as_visitor(db: Session, test_case: TestCase, profile: AuthProfile | None) -> bool:
    """Whether the test starts without the login of the run.

    A test written before the project had a login does not say so. Signed in, pages such as "Forgot password" send the
    browser on to the dashboard, and the test would fail although the page is fine. Then the exploration tells.
    """
    session = (test_case.structured_definition or {}).get("session")
    if session or profile is None:
        return session == "anonymous"
    route = test_case.target_identifier or "/"
    pages = (
        db.query(DiscoveredPage)
        .filter(DiscoveredPage.project_id == test_case.project_id, DiscoveredPage.route_path.in_({route, route.rstrip("/") or "/"}))
        .order_by(DiscoveredPage.id.desc())
        .all()
    )
    if not pages:
        return False
    newest = [p for p in pages if p.crawl_batch_id == pages[0].crawl_batch_id]
    access = {(p.interactive_elements or {}).get("access") for p in newest} - {None}
    # Found before there was a login: so a visitor can open it. On Windows both can get the same time: its clock moves in steps.
    return "public" in access if access else newest[0].discovered_at <= profile.created_at


class FrontendExecutor:
    """Executes approved frontend test cases in isolated Playwright browser contexts."""

    def __init__(self, db: Session, limits: ExecutionLimits | None = None) -> None:
        self.db = db
        self.limits = limits or ExecutionLimits()
        self.evidence = EvidenceCollector(db)
        self.reviewer = ResultReviewer()

    @staticmethod
    def _run_step(
        page: Page, idx: int, step: dict[str, Any], handler: Callable[..., None],
        ctx: dict[str, Any], retry_log: list[dict[str, Any]], max_retries: int,
    ) -> None:
        """Run one step and look whether it did what it should."""
        action = step.get("action")
        if action in _ACTS_ON_PAGE and close_leftover_message(page, ctx, step):
            ctx.setdefault("notes", []).append(
                f"The website's message “{ctx['page_messages'][-1]}” was still open, so the tool closed it with OK first."
            )
        before = page_mark(page, ctx) if action in ("click", "double_click") else None
        ExecutionRecoveryService.run_step_with_recovery(page, idx, step, handler, ctx, retry_log, max_retries)
        note = None
        if action in ("click", "double_click"):
            note = click_note(page, before, ctx)
        elif action in ("fill", "type"):
            wanted = ActionExecutor.resolve_step_value(step.get("value"), ctx["secret_map"])
            lost = field_lost_text(page, step, wanted, ctx)
            if lost:  # the website emptied the field while it was still loading
                handler(page, step, ctx)
                lost = field_lost_text(page, step, wanted, ctx)
                note = "The field was empty after typing." if lost else "The website emptied the field, so it was filled in again."
            elif lost is None:
                note = "The field shows something else than what was typed."
        if note:
            ctx.setdefault("notes", []).append(note)

    @staticmethod
    def _note_problem(
        page: Page, exc: Exception, code: str, idx: int, step: dict[str, Any], state: dict[str, Any],
        selector: Any, ctx: dict[str, Any], take_picture: bool, goes_on: bool,
    ) -> StepProblem:
        """Keep everything about a step that did not work, because the test goes on and the page will change."""
        picture = None
        _mark_problem(page, step.get("selector") or selector, str(redact_sensitive_data(str(exc))).split("\n")[0])
        if take_picture:
            try:
                _mask_sensitive_inputs(page)
                picture = page.screenshot(full_page=True)
                state["screenshot"] = "failure"
            except Exception:
                pass
        minor = goes_on and is_minor(step, code)
        state["minor"] = minor
        notes = [*(ctx.pop("notes", None) or [])]
        if goes_on:
            notes.append("This step was not needed, so the test went on." if minor else "This step did not work. The test went on.")
        state["status"] = "failed" if isinstance(exc, AssertionError) else "error"
        state["error"] = redact_sensitive_data(str(exc))
        state["notes"] = redact_sensitive_data(notes)
        return StepProblem(
            index=idx - 1, error=exc, action=str(step.get("action") or ""), selector=selector, page_url=page.url,
            screenshot=picture, diagnostics=ctx.pop("element_diagnostics", None), minor=minor,
        )

    @staticmethod
    def _undone(steps: list[dict[str, Any]], states: list[dict[str, Any]]) -> bool:
        """Whether the test itself put the old settings back, or had none to put back."""
        first = next((i for i, s in enumerate(steps) if s.get("action") == "restore_value"), None)
        return first is None or all(s["status"] == "passed" for s in states[first:])

    @staticmethod
    def _put_settings_back(page: Page | None, steps: list[dict[str, Any]], ctx: dict[str, Any]) -> bool | None:
        """A test that stops after Save must not leave the website changed: run its own steps that undo the change.

        None when there is nothing to undo, otherwise whether it worked.
        """
        first = next((i for i, s in enumerate(steps) if s.get("action") == "restore_value"), None)
        if page is None or first is None or not ctx.get("may_be_saved"):
            return None
        opened = next((s for s in reversed(steps[:first]) if s.get("action") == "navigate"), None)
        undo = []
        for step in steps[first:]:
            if step.get("action") == "navigate":
                break
            undo.append(step)
        try:
            for step in [*([opened] if opened else []), *undo]:
                FRONTEND_ACTION_REGISTRY[step["action"]](page, step, ctx)
            for step in (s for s in undo if s["action"] == "restore_value"):
                if opened:
                    ActionExecutor.navigate(page, opened, ctx)
                AssertionEngine.assert_value(page, step, ctx)
            return True
        except Exception as exc:
            logger.warning("The settings changed by the test could not be put back: %s", type(exc).__name__)
            return False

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
        should_continue: Callable[[], bool] | None = None,
    ) -> TestRun:
        """Run the tests in order. should_continue is asked before each one, so a cancelled run stops."""
        enforce_test_execution_policy(
            project, test_cases, confirm_destructive=confirm_destructive
        )

        secret_map: dict[str, str] = {}
        storage_state_path: str | None = None
        if auth_profile is not None:
            creds = decrypt_credentials(auth_profile.encrypted_credentials)
            if creds.get("username"):
                secret_map["{{AUTH_USERNAME}}"] = str(creds["username"])
            if creds.get("password"):
                secret_map["{{AUTH_PASSWORD}}"] = str(creds["password"])
            if auth_profile.storage_state_path and Path(auth_profile.storage_state_path).exists():
                storage_state_path = auth_profile.storage_state_path

        if test_run.status not in ("cancelled", "failed"):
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
                if should_continue is not None and not should_continue():
                    break
                live_view.announce(tc.id, tc.title or "", len((tc.structured_definition or {}).get("steps") or []))
                ExecutionRecoveryService.recover_browser_if_needed(browser_manager)
                as_visitor = _opens_as_visitor(self.db, tc, auth_profile)
                # After a login that failed no other is tried: that could lock the account.
                if storage_state_path and auth_profile is not None and not project.login_once_per_run and not as_visitor:
                    storage_state_path = self._log_in_again(auth_profile, project, allow_local)
                result_status = self._execute_single_test(
                    browser_manager=browser_manager,
                    test_run=test_run,
                    project=project,
                    test_case=tc,
                    secret_map=secret_map,
                    storage_state_path=storage_state_path,
                    allow_local=allow_local,
                    base_config=browser_config,
                    as_visitor=as_visitor,
                )
                if result_status == "passed":
                    passed += 1
                elif result_status == "failed":
                    failed += 1
                else:
                    errors += 1

        if finalize_run:
            if complete_run(self.db, test_run, passed=passed, failed=failed, errors=errors):
                ReportGeneratorService(self.db).generate_for_run(test_run)
        else:
            self.db.commit()
            self.db.refresh(test_run)
        return test_run

    def _log_in_again(self, profile: AuthProfile, project: Project, allow_local: bool) -> str | None:
        """A new login for the next test. None when it fails: the test is then reported as blocked."""
        if not decrypt_credentials(profile.encrypted_credentials).get("password"):
            return profile.storage_state_path  # made in the live browser, so only the saved session exists
        # The browser of this run is open, and Playwright allows one per thread. This thread waits meanwhile.
        with ThreadPoolExecutor(max_workers=1) as other:
            result = other.submit(AuthManager(self.db).authenticate_frontend, profile, project, allow_local=allow_local).result()
        if not result.success:
            logger.warning("Login before a test of project %s failed: %s", project.id, result.message)
        return result.storage_state_path if result.success else None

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
        as_visitor: bool = False,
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
        scenario: BrowserScenario | None = None
        scenario_error: BrowserScenarioError | None = None
        session = definition.get("session")
        if as_visitor or session == "anonymous":
            storage_state_path = None
            if "{{AUTH_" not in str(definition.get("steps")):
                secret_map = {}
        try:
            if session == "authenticated" and not storage_state_path:
                raise BrowserScenarioError(
                    "This test needs a signed-in browser, but the project has no login that works. "
                    "Check the login in the Website tab of the project."
                )
            scenario = compile_browser_scenario(
                definition,
                base_url=project.base_url,
                available_secrets=secret_map,
                authenticated=bool(secret_map or storage_state_path),
            )
        except BrowserScenarioError as exc:
            scenario_error = exc
        steps_list = [s.params for s in scenario.steps] if scenario else []
        step_results: list[dict[str, Any]] = [
            {"step": i, "source": s.source, "action": s.action, "target": s.target, "status": "not_run"}
            for i, s in enumerate(scenario.steps if scenario else [], start=1)
        ]
        current_step: dict[str, Any] | None = None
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

        is_sensitive_session = _is_sensitive_test_session({"steps": steps_list}, secret_map, storage_state_path)
        want_video = base_config.record_video if base_config else True
        if settings.DISABLE_VIDEO_FOR_SENSITIVE_SESSIONS and not _may_record_video(
            {"steps": steps_list}, secret_map, storage_state_path
        ):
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
        pause_ms = settings.VIDEO_STEP_PAUSE_MS if want_video else 0
        paused_s = 0.0  # not counted as time that the test itself needed
        trace_tmp: Path | None = tmp_dir / "trace.zip"

        result_status = "passed"
        error_desc: str | None = None
        actual_result = "All assertions passed."
        screenshot_bytes: bytes | None = None
        step_screenshots: list[tuple[str, bytes]] = []
        current_action: str | None = "navigate"
        current_selector: str | None = None
        forensic_snapshot: dict[str, Any] | None = None
        final_url: str | None = None
        # Set before anything can fail: the error handlers and the saved result read them.
        requests_log: list[dict[str, Any]] = []
        responses_log: list[dict[str, Any]] = []
        step_timings: list[dict[str, Any]] = []
        page_opened: tuple[str, float] | None = None
        navigation_ms = 0
        exec_ctx: dict[str, Any] = {}
        problems: list[StepProblem] = []  # steps that did not work although the test went on
        facts: dict[str, Any] = {}
        strength: CheckStrength | None = None
        live: live_view.Film | None = None  # somebody may watch the test while it runs

        def _on_page_crash() -> None:
            nonlocal page_crashed
            page_crashed = True

        try:
            try:
                if scenario is None:
                    raise scenario_error or BrowserScenarioError("The scenario could not be read.")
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
                # The recording begins with the page, so this is second 0 of the video.
                page_opened = (utc_now().isoformat(), time.monotonic())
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
                live = live_view.film(page, test_case_id=test_case.id, title=test_case.title or "", steps=len(steps_list), responses=responses_log, console=console_errors)

                start_url = scenario.start_url or steps_list[0]["url"]
                full_start = resolve_route(project.base_url, start_url)
                current_selector = full_start

                exec_ctx = {
                    "project_id": project.id,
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
                    "typed_only": [],  # texts typed since the last click, see AssertionEngine.assert_text
                    "remember": remembered_fields(steps_list),
                    "expected_statuses": scenario.expected_statuses,
                    "expects_homepage": scenario.expects_homepage,
                    # May answer "Yes" to the website's "Are you sure?": only for an approved data-changing test.
                    "may_change_data": bool(test_case.is_destructive) and project.environment_type != "production",
                    # A test of a refused form expects "… is required": then the tool never fills the field in.
                    "expects_refusal": bool(EXPECTS_REFUSAL_RE.search(test_case.title or "")),
                    "next_step": None,
                    "current_step": None,
                }
                close_late_messages(page, exec_ctx, _ACTS_ON_PAGE)
                strength = CheckStrength(expects_refusal=exec_ctx["expects_refusal"])

                if scenario.start_url:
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
                    ActionExecutor.verify_landing(page, full_start, exec_ctx)
                    navigation_ms = int((time.monotonic() - t_nav) * 1000)
                    if settings.ENABLE_VISUAL_INDICATORS:
                        _show_visual_indicator(page, f"Open: {start_url}")
                    if effective_config.record_screenshots and settings.CAPTURE_STEP_SCREENSHOTS:
                        try:
                            step_screenshots.append(("step_00_initial", page.screenshot(full_page=False)))
                        except Exception:
                            pass

                paused_s += _hold(page, pause_ms)
                # While a page opens, before the test does anything on it: a script error then is the page's own.
                load_windows: list[list[float | None]] = [[float("-inf"), None]]
                for idx, step in enumerate(steps_list, start=1):
                    current_step = step_results[idx - 1]
                    if (time.monotonic() - t0 - paused_s) > test_timeout_s:
                        if problems:  # the first problem is the reason, not the time that it took
                            current_step = None
                            break
                        raise BlockedTestError(
                            f"Overall test timeout ({test_timeout_s}s) exceeded before step {idx}."
                        )
                    if page_crashed:
                        raise InfrastructureTestError("Page crashed unexpectedly during test execution.")

                    action = step.get("action")
                    exec_ctx["next_step"] = steps_list[idx] if idx < len(steps_list) else None
                    exec_ctx["current_step"] = step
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
                    if live is not None:
                        live.step(idx, _format_step_label(step))
                        # Without a video the steps follow at once; a person who watches needs a moment for each.
                        if not pause_ms and live.watched() and not _is_check(step):
                            paused_s += _hold(page, settings.VIDEO_STEP_PAUSE_MS // 2)
                    if settings.ENABLE_VISUAL_INDICATORS:
                        _show_visual_indicator(
                            page,
                            f"Step {idx}: {_format_step_label(step)}",
                            selector=step.get("selector"),
                            is_click=(action == "click"),
                        )
                    # Never before a check: a short "Saved" message could be gone by then.
                    if not _is_check(step):
                        paused_s += _hold(page, pause_ms)

                    t_step = time.monotonic()
                    if load_windows[-1][1] is None and action != "navigate" and not _is_check(step):
                        load_windows[-1][1] = t_step
                    if action == "navigate" and load_windows[-1][1] is not None:
                        load_windows.append([t_step, None])
                    if action == "navigate":
                        strength.page_opened()
                    elif action in _ACTS_ON_PAGE:
                        strength.before_action(page)
                    try:
                        self._run_step(page, idx, step, handler, exec_ctx, retry_log, max_step_retries)
                    except Exception as exc:
                        # Saved before anything else: this may be the step that ends the test.
                        step_timings.append(
                            {
                                "step": idx,
                                "action": action,
                                "at_ms": int((t_step - page_opened[1]) * 1000),
                                "duration_ms": int((time.monotonic() - t_step) * 1000),
                            }
                        )
                        code = ErrorClassifier.classify(exc).code
                        if page_crashed or not can_carry_on(
                            page, code, str(exc), steps_list, idx - 1, len(problems), exec_ctx
                        ):
                            if not problems:
                                raise
                            goes_on = False
                        else:
                            goes_on = True
                        problems.append(
                            self._note_problem(page, exc, code, idx, step, current_step, current_selector, exec_ctx,
                                               effective_config.record_screenshots and all(p.minor for p in problems), goes_on)
                        )
                        if live is not None:
                            live.done(idx, "failed" if isinstance(exc, AssertionError) else "error")
                        paused_s += _hold(page, pause_ms * 2)  # the red box stays in the video long enough to see
                        if goes_on:
                            _unmark_problem(page)
                        for key in ("timeout_ms", "element_timeout_ms", "action_timeout_ms", "assertion_timeout_ms"):
                            exec_ctx[key] = min(exec_ctx[key], SHORT_TIMEOUT_MS)
                        current_step = None
                        if not goes_on:
                            break
                        continue
                    step_timings.append(
                        {
                            "step": idx,
                            "action": action,
                            "at_ms": int((t_step - page_opened[1]) * 1000),
                            "duration_ms": int((time.monotonic() - t_step) * 1000),
                        }
                    )
                    if action in ("fill", "type") and not _SEARCH_FIELD_RE.search(
                        f"{step.get('selector')} {step.get('target_description')} {step.get('placeholder')}"
                    ):
                        exec_ctx["typed_only"].append(str(step.get("value") or ""))
                    elif action not in _PASSIVE_ACTIONS:
                        exec_ctx["typed_only"].clear()
                    if exec_ctx.get("notes"):
                        current_step["notes"] = redact_sensitive_data(exec_ctx.pop("notes"))
                    if action == "click" and exec_ctx.get("page_messages"):
                        said = exec_ctx.pop("page_messages")
                        current_step["page_messages"] = redact_sensitive_data(said)
                        if pause_ms and settings.ENABLE_VISUAL_INDICATORS:
                            _show_page_message(page, said)
                            paused_s += _hold(page, pause_ms * 2)  # long enough to read it
                    current_step["status"] = "passed"
                    if live is not None:
                        live.done(idx, "passed")
                    current_step = None
                    strength.check_passed(page, step)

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
                            step_results[idx - 1]["screenshot"] = step_screenshots[-1][0]
                        except Exception:
                            pass
                    if idx < len(steps_list) and not _is_check(steps_list[idx]):
                        paused_s += _hold(page, pause_ms if _is_check(step) else pause_ms // 2)

                mark_page_load_errors(console_errors, load_windows)
                serious = next((p for p in problems if not p.minor), None) or (
                    problems[0] if any(s["status"] == "not_run" for s in step_results) else None
                )
                if serious is not None:
                    current_action, current_selector = serious.action, serious.selector
                    raise serious.error
                if not scenario.verifies:
                    raise BrowserScenarioError(
                        "All steps ran, but the scenario has no executable assertion, so nothing shows that the "
                        "expected result was reached."
                    )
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
                only_on_load = bool(first_party_js) and all(e.get("on_page_load") for e in first_party_js)
                if first_party_js and (not strict_console or only_on_load):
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
                        "All checks passed. The page also has a script error as soon as it opens, before the test "
                        f"does anything: \"{_short_js(first_party_js)}\". That is a separate problem of the page, "
                        "not caused by what this test did."
                        if only_on_load
                        else "All functional assertions passed with uncorroborated JavaScript warnings."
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
                if problems:
                    forensic_snapshot = forensic_snapshot or {"page_url": page.url, "execution_state": "COMPLETED"}
                    forensic_snapshot.update(functional_outcome="PASSED_WITH_WARNINGS", bug_classification="INCONCLUSIVE")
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

            _hold(page, pause_ms)  # the result stays visible at the end of the video
            if not page_crashed and page is not None:
                facts = page_facts(page, steps_list)
                if facts and strength is not None and strength.proves_nothing:
                    facts["compared_with_before"] = strength.comparison(page)
            first = next((p for p in problems if not p.minor), problems[0] if problems else None)
            if first is not None and result_status != "passed" and forensic_snapshot is not None:
                # The report shows the moment when it went wrong, not the page where the test ended.
                forensic_snapshot["page_url"] = first.page_url or forensic_snapshot.get("page_url")
                screenshot_bytes = first.screenshot or screenshot_bytes
                if first.diagnostics:
                    forensic_snapshot["element_diagnostics"] = first.diagnostics
            put_back = None
            if current_step is not None or (problems and not self._undone(steps_list, step_results)):
                put_back = self._put_settings_back(page, steps_list, exec_ctx)
            elif problems and exec_ctx.get("may_be_saved") and any(s.get("action") == "restore_value" for s in steps_list):
                put_back = True
            if put_back is not None:
                forensic_snapshot = forensic_snapshot or {}
                forensic_snapshot["settings_put_back"] = put_back

            duration_ms = int((time.monotonic() - t0) * 1000)
        finally:
            if current_step is not None and exec_ctx.get("notes"):
                current_step["notes"] = redact_sensitive_data(exec_ctx.pop("notes"))
            if current_step is not None:
                current_step["status"] = "failed" if result_status == "failed" else "error"
                current_step["error"] = error_desc
                if screenshot_bytes is not None:
                    current_step["screenshot"] = "failure"
            try:
                final_url = redact_url(page.url) if page is not None else None
            except Exception:
                final_url = None
            if live is not None:
                live.finish()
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
            if forensic_snapshot is None:
                forensic_snapshot = {}
            review = None
            if worth_asking(result_status, step_results, facts):
                review = self.reviewer.review(
                    title=test_case.title, goal=test_case.expected_result or test_case.description or "",
                    steps=steps_list, states=step_results, facts=facts,
                )
            before_review = result_status
            if result_status == "passed" and strength is not None and strength.proves_nothing:
                result_status, changes = outcome_of_empty_checks(review)
                forensic_snapshot.update(changes)
                if changes:
                    actual_result = EMPTY_CHECKS
                if result_status == "error":
                    error_desc = f"{EMPTY_CHECKS} {review['reason']}" if review else EMPTY_CHECKS
            elif review is not None:
                result_status, changes = reviewed_outcome(result_status, forensic_snapshot, steps_list, step_results, review)
                forensic_snapshot.update(changes)
            if review is not None:
                forensic_snapshot["review"] = review
                if result_status != before_review:
                    forensic_snapshot["status_before_review"] = before_review
            forensic_snapshot["step_results"] = step_results
            forensic_snapshot["final_url"] = final_url
            if scenario is not None and (scenario.preconditions or scenario.warnings):
                # Stated by the scenario but not something the browser can check.
                forensic_snapshot["scenario_notes"] = {
                    "unverified_preconditions": scenario.preconditions,
                    "warnings": scenario.warnings,
                }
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
                    "started_at": page_opened[0] if page_opened else None,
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
                final_url,
            )
        finally:
            self.evidence.cleanup_temp_dir(tmp_dir)

        return result_status
