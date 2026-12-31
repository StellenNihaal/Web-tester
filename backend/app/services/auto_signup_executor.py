import logging
import re
import time
from datetime import timezone
from typing import Any, Callable
from urllib.parse import urlparse

from playwright.sync_api import Page

from app.automation.browser_engine import BrowserConfig, BrowserContextManager, BrowserManager, PageManager
from app.automation.evidence_collector import EvidenceCollector
from app.automation.frontend_executor import _SENSITIVE_MASK_INIT_JS, _mask_sensitive_inputs
from app.automation.playwright_services import BlockedTestError, InfrastructureTestError, NavigationService
from app.automation.telemetry import TelemetryCollector, correlate_js_errors_with_api_requests
from app.database.base import utc_now
from app.models.execution import TestResult
from app.models.project import Project
from app.schemas.auto_signup import (
    AutoSignupBatchApproval,
    AutoSignupExecutionResult,
    AutoSignupScenario,
    AutoSignupValidationErrorItem,
    SignupFieldSchema,
    SignupFormSchema,
    TenantRedirectInfo,
)
from app.security.access_control import may_use_project
from app.security.execution_policy import ExecutionLimits, ExecutionPolicyError
from app.security.redaction import redact_sensitive_data, redact_url
from app.security.target_validation import TargetValidationError, extract_hostname, is_domain_allowed, validate_target_url

logger = logging.getLogger(__name__)

_DUPLICATE_ACCOUNT_PATTERNS = (
    "already exists",
    "already registered",
    "already in use",
    "already taken",
    "account already",
    "email already",
    "user already",
    "duplicate account",
    "duplicate email",
)

_SUCCESS_TEXT_PATTERNS = (
    "account created",
    "successfully registered",
    "registration successful",
    "signup successful",
    "welcome",
    "verify your email",
    "check your email",
    "workspace created",
)


class AutoSignupAuthorizationError(ExecutionPolicyError):
    """Raised when an Auto Signup batch approval, domain, tenant, or environment check fails."""


def _is_sensitive_field(field: SignupFieldSchema) -> bool:
    name_low = (field.name or "").lower()
    return field.semantic_type in ("password", "confirm_password", "otp") or any(
        k in name_low for k in ("password", "passwd", "otp", "secret", "token", "api_key", "apikey", "access_key", "credential")
    )


def scrub_scenario_secrets(value: Any, scenario: AutoSignupScenario) -> Any:
    """Recursively redact sensitive keys and any echoed sensitive scenario values."""
    redacted = redact_sensitive_data(value)
    secrets: list[str] = []
    sens_set = set(scenario.sensitive_fields)
    for k, v in scenario.field_values.items():
        if not isinstance(v, str) or len(v) < 3:
            continue
        low = k.lower()
        if k in sens_set or any(
            s in low for s in ("password", "passwd", "otp", "secret", "token", "api_key", "apikey", "access_key", "credential")
        ):
            secrets.append(v)

    if not secrets:
        return redacted

    def _walk(item: Any) -> Any:
        if isinstance(item, str):
            out = item
            for sec in secrets:
                if sec in out:
                    out = out.replace(sec, "[REDACTED]")
            return out
        if isinstance(item, list):
            return [_walk(x) for x in item]
        if isinstance(item, tuple):
            return [_walk(x) for x in item]
        if isinstance(item, dict):
            return {k: _walk(v) for k, v in item.items()}
        return item

    return _walk(redacted)


def _normalize_dt_utc(dt):
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _best_css_or_locator(page: Page, field: SignupFieldSchema):
    """Resolve a Playwright Locator for a discovered SignupFieldSchema."""
    for loc_spec in field.locators or []:
        strat = loc_spec.get("strategy")
        val = loc_spec.get("value")
        if not val:
            continue
        if strat == "test_id":
            return page.get_by_test_id(val).first
        if strat == "css":
            return page.locator(val).first
        if strat == "placeholder":
            return page.get_by_placeholder(val).first
        if strat == "label":
            return page.get_by_label(val).first
    if field.name:
        return page.locator(f'[name="{field.name}"]').first
    return None


def _detect_live_captcha_or_otp(page: Page) -> tuple[bool, bool]:
    """Detect visible CAPTCHA or OTP challenges on the live page without bypassing them."""
    try:
        info = page.evaluate(
            """() => {
                const isVis = (el) => {
                    if (!el) return false;
                    const s = window.getComputedStyle ? window.getComputedStyle(el) : null;
                    if (s && (s.display === 'none' || s.visibility === 'hidden')) return false;
                    return !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
                };
                const cap = Array.from(document.querySelectorAll(
                    '[class*="captcha" i], [id*="captcha" i], iframe[src*="recaptcha" i], iframe[src*="hcaptcha" i], iframe[src*="turnstile" i], [data-sitekey]'
                )).some(isVis);
                const otpInput = Array.from(document.querySelectorAll(
                    'input[autocomplete="one-time-code"], input[name*="otp" i], input[id*="otp" i], input[placeholder*="otp" i], input[placeholder*="verification code" i]'
                )).some(isVis);
                const txt = (document.body ? (document.body.innerText || '') : '').toLowerCase();
                const otpText = /(enter|verify).{0,25}(otp|one-time|verification code|2fa|mfa)/.test(txt);
                return { hasCaptcha: cap, hasOtp: otpInput || otpText };
            }"""
        )
        return bool(info.get("hasCaptcha")), bool(info.get("hasOtp"))
    except Exception:
        return False, False


def _collect_html5_validity(page: Page) -> list[AutoSignupValidationErrorItem]:
    """Collect native HTML5 constraint validation messages for visible form controls."""
    try:
        items = page.evaluate(
            """() => {
                const out = [];
                document.querySelectorAll('input, select, textarea').forEach((el) => {
                    if (typeof el.checkValidity === 'function' && !el.checkValidity()) {
                        const name = el.getAttribute('name') || el.getAttribute('id') || null;
                        if (el.validationMessage) {
                            out.push({ field: name, message: el.validationMessage });
                        }
                    }
                });
                return out;
            }"""
        )
        return [
            AutoSignupValidationErrorItem(
                field=item.get("field"),
                message=str(item.get("message") or ""),
                source="html5",
            )
            for item in (items or [])
            if item.get("message")
        ]
    except Exception:
        return []


def _collect_ui_messages(page: Page) -> dict[str, Any]:
    """Inspect visible validation errors, status alerts, and page text after submission."""
    try:
        return page.evaluate(
            """() => {
                const isVis = (el) => {
                    if (!el) return false;
                    const s = window.getComputedStyle ? window.getComputedStyle(el) : null;
                    if (s && (s.display === 'none' || s.visibility === 'hidden')) return false;
                    return !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
                };
                const errSelectors = [
                    '[role="alert"]',
                    '[aria-live="assertive"]',
                    '[aria-live="polite"]',
                    '.error',
                    '.error-message',
                    '.field-error',
                    '.invalid-feedback',
                    '.validation-error',
                    '[data-error-for]',
                    '[data-validation-error]'
                ];
                const errors = [];
                const seen = new Set();
                document.querySelectorAll(errSelectors.join(',')).forEach((el) => {
                    if (!isVis(el)) return;
                    const msg = (el.innerText || el.textContent || '').trim();
                    if (!msg || seen.has(msg)) return;
                    seen.add(msg);
                    const field = el.getAttribute('data-error-for') || el.getAttribute('data-field') || null;
                    errors.push({ field, message: msg.slice(0, 300) });
                });
                const bodyText = (document.body ? (document.body.innerText || '') : '').trim().slice(0, 2000);
                return { errors, bodyText, title: document.title || '' };
            }"""
        )
    except Exception:
        return {"errors": [], "bodyText": "", "title": ""}


class AutoSignupExecutor:
    """Executes authorized Auto Signup scenarios in isolated Playwright contexts with outcome verification."""

    def __init__(
        self,
        *,
        browser_manager: BrowserManager | None = None,
        evidence_collector: EvidenceCollector | None = None,
        limits: ExecutionLimits | None = None,
    ) -> None:
        self.browser_manager = browser_manager
        self.evidence_collector = evidence_collector
        self.limits = limits or ExecutionLimits()

    @staticmethod
    def verify_authorization(
        project: Project,
        target_url: str,
        scenario: AutoSignupScenario,
        approval: AutoSignupBatchApproval | None,
        *,
        allow_local: bool = False,
        requesting_user_id: int | None = None,
        is_admin: bool = False,
    ) -> None:
        """Enforce strict batch approval, ownership, environment, SSRF, domain, and tenant authorization."""
        if approval is None:
            raise AutoSignupAuthorizationError("Auto Signup execution requires an explicit AutoSignupBatchApproval.")
        if approval.project_id != project.id:
            raise AutoSignupAuthorizationError(
                f"Approval project_id ({approval.project_id}) does not match project ({project.id})."
            )
        if requesting_user_id is not None:
            if approval.requested_by_user_id != requesting_user_id:
                raise AutoSignupAuthorizationError(
                    f"Approval belongs to user {approval.requested_by_user_id}, not requesting user {requesting_user_id}."
                )
            if not is_admin and not may_use_project(project, requesting_user_id):
                raise AutoSignupAuthorizationError(
                    f"User {requesting_user_id} may not use project {project.id}."
                )
        if project.environment_type == "production" or approval.environment_type == "production":
            raise AutoSignupAuthorizationError(
                "Refusing to execute Auto Signup submission against production environment."
            )
        if approval.expires_at is not None:
            now_utc = _normalize_dt_utc(utc_now())
            exp_utc = _normalize_dt_utc(approval.expires_at)
            if exp_utc <= now_utc:
                raise AutoSignupAuthorizationError("Auto Signup batch approval has expired.")
        if not approval.approved_scenario_ids:
            raise AutoSignupAuthorizationError(
                "Auto Signup batch approval must explicitly list non-empty approved_scenario_ids."
            )
        if len(approval.approved_scenario_ids) != len(set(approval.approved_scenario_ids)):
            raise AutoSignupAuthorizationError(
                "Auto Signup batch approval contains duplicate approved_scenario_ids."
            )
        if scenario.scenario_id not in approval.approved_scenario_ids:
            raise AutoSignupAuthorizationError(
                f"Scenario '{scenario.scenario_id}' is not included in approved_scenario_ids."
            )

        try:
            validated_url = validate_target_url(
                target_url,
                allowed_domains=project.allowed_domains,
                allow_local=allow_local,
                allowed_tenant_subdomains=approval.authorized_tenant_subdomains or None,
            )
            host = extract_hostname(validated_url)
        except TargetValidationError as exc:
            raise AutoSignupAuthorizationError(str(exc)) from exc

        approval_domain = approval.target_domain.lower().strip(".")
        if not is_domain_allowed(
            host,
            [approval_domain],
            allowed_tenant_subdomains=approval.authorized_tenant_subdomains or None,
        ):
            raise AutoSignupAuthorizationError(
                f"Target host '{host}' is not authorized by approval target_domain '{approval.target_domain}'."
            )

    def _populate_step_fields(
        self,
        page: Page,
        step_fields: list[SignupFieldSchema],
        scenario: AutoSignupScenario,
        history: list[dict[str, Any]],
    ) -> None:
        action_timeout = int(self.limits.action_timeout_ms)
        for field in step_fields:
            if not field.name or field.name not in scenario.field_values:
                continue
            if field.field_type == "hidden" or field.semantic_type in ("otp", "captcha"):
                continue
            raw_val = scenario.field_values[field.name]
            if raw_val is None:
                continue

            locator = _best_css_or_locator(page, field)
            if locator is None:
                continue
            try:
                if not locator.is_visible():
                    continue
            except Exception:
                continue

            ftype = field.field_type.lower()
            is_sens = _is_sensitive_field(field) or field.name in scenario.sensitive_fields
            logged_val = "[REDACTED]" if is_sens else raw_val

            if ftype == "checkbox":
                if raw_val is True:
                    locator.check(timeout=action_timeout)
                elif raw_val is False:
                    locator.uncheck(timeout=action_timeout)
                history.append({"action": "checkbox", "field": field.name, "value": logged_val, "status": "ok"})
            elif ftype == "select":
                str_val = str(raw_val)
                if str_val:
                    locator.select_option(str_val, timeout=action_timeout)
                else:
                    # Leave unselected or choose empty option if present
                    try:
                        locator.select_option("", timeout=1000)
                    except Exception:
                        pass
                history.append({"action": "select", "field": field.name, "value": logged_val, "status": "ok"})
            elif ftype == "radio":
                radio_loc = page.locator(f'input[type="radio"][name="{field.name}"][value="{raw_val}"]').first
                radio_loc.check(timeout=action_timeout)
                history.append({"action": "radio", "field": field.name, "value": logged_val, "status": "ok"})
            elif ftype == "combobox":
                locator.click(timeout=action_timeout)
                opt = page.locator(f'[role="option"][data-value="{raw_val}"], [role="option"]:has-text("{raw_val}")').first
                opt.click(timeout=action_timeout)
                history.append({"action": "combobox", "field": field.name, "value": logged_val, "status": "ok"})
            else:
                locator.fill(str(raw_val), timeout=action_timeout)
                history.append({"action": "fill", "field": field.name, "value": logged_val, "status": "ok"})

    def _find_and_click_step_button(self, page: Page, *, is_final: bool, form: SignupFormSchema) -> bool:
        if is_final and form.submit_button:
            for loc_spec in form.submit_button.get("locators") or []:
                strat = loc_spec.get("strategy")
                val = loc_spec.get("value")
                if strat == "css" and val:
                    page.locator(val).first.click(timeout=self.limits.action_timeout_ms)
                    return True
                if strat == "test_id" and val:
                    page.get_by_test_id(val).first.click(timeout=self.limits.action_timeout_ms)
                    return True
            btn_text = form.submit_button.get("text")
            if btn_text:
                page.get_by_role("button", name=btn_text).first.click(timeout=self.limits.action_timeout_ms)
                return True

        if not is_final:
            next_btn = page.locator(
                'button:has-text("Next"), button:has-text("Continue"), button:has-text("Proceed"), input[type="button"][value*="Next" i], input[type="button"][value*="Continue" i]'
            ).first
            if next_btn.count() > 0 and next_btn.is_visible():
                next_btn.click(timeout=self.limits.action_timeout_ms)
                return True
        else:
            sub_btn = page.locator('button[type="submit"], input[type="submit"]').first
            if sub_btn.count() > 0 and sub_btn.is_visible():
                sub_btn.click(timeout=self.limits.action_timeout_ms)
                return True
        return False

    def execute_scenario(
        self,
        *,
        project: Project,
        target_url: str,
        form: SignupFormSchema,
        scenario: AutoSignupScenario,
        approval: AutoSignupBatchApproval | None,
        allow_local: bool = False,
        test_result: TestResult | None = None,
        on_before_submit: Callable[[], None] | None = None,
    ) -> AutoSignupExecutionResult:
        """Execute a single Auto Signup scenario in an isolated Playwright browser context."""
        started_at = utc_now()
        self.verify_authorization(project, target_url, scenario, approval, allow_local=allow_local)

        allowed_tenants = (approval.authorized_tenant_subdomains or None) if approval else None
        history: list[dict[str, Any]] = []
        evidence_refs: list[dict[str, Any]] = []
        telemetry = TelemetryCollector(allowed_domains=project.allowed_domains, test_case_id=None)
        requests_log: list[dict[str, Any]] = []
        responses_log: list[dict[str, Any]] = []

        owns_browser = self.browser_manager is None
        bm = self.browser_manager or BrowserManager(browser_type="chromium", headless=True)
        if owns_browser:
            bm.start()

        ctx_mgr = BrowserContextManager(bm)
        context = None
        page: Page | None = None
        redirect_info: TenantRedirectInfo | None = None
        submission_attempted = False
        final_url: str | None = None
        page_title: str | None = None
        error_details: str | None = None

        try:
            # Disable video and trace snapshots for credentialed signup sessions
            cfg = BrowserConfig(
                browser_type=bm.browser_type,
                headless=bm.headless,
                record_screenshots=True,
                record_video=False,
                record_trace=False,
                trace_snapshots=False,
                navigation_timeout_ms=self.limits.navigation_timeout_ms,
                element_timeout_ms=self.limits.element_timeout_ms,
                action_timeout_ms=self.limits.action_timeout_ms,
                assertion_timeout_ms=self.limits.assertion_timeout_ms,
            )
            context = ctx_mgr.open_isolated_context(cfg)
            try:
                context.add_init_script(_SENSITIVE_MASK_INIT_JS)
            except Exception:
                pass

            page = PageManager.create_page(
                context,
                console_errors=telemetry.console_errors,
                network_errors=telemetry.network_errors,
                telemetry=telemetry,
            )

            def _on_req(req) -> None:
                rtype = req.resource_type or ""
                if rtype not in ("document", "xhr", "fetch") or len(requests_log) >= 40:
                    return
                requests_log.append(
                    {
                        "request_id": telemetry.get_request_id(req),
                        "method": req.method,
                        "url": redact_url(req.url),
                        "resource_type": rtype,
                        "timestamp": utc_now().isoformat(),
                        "_ts": time.monotonic(),
                    }
                )

            def _on_resp(resp) -> None:
                try:
                    rtype = resp.request.resource_type or ""
                    if rtype not in ("document", "xhr", "fetch") or len(responses_log) >= 40:
                        return
                    responses_log.append(
                        {
                            "request_id": telemetry.get_request_id(resp.request),
                            "method": resp.request.method or "",
                            "url": redact_url(resp.url),
                            "status": resp.status,
                            "resource_type": rtype,
                            "timestamp": utc_now().isoformat(),
                            "_ts": time.monotonic(),
                        }
                    )
                except Exception:
                    pass

            page.on("request", _on_req)
            page.on("response", _on_resp)

            nav_ctx: dict[str, Any] = {
                "allowed_domains": project.allowed_domains,
                "allowed_tenant_subdomains": allowed_tenants,
                "allow_local": allow_local,
                "navigation_timeout_ms": self.limits.navigation_timeout_ms,
                "element_timeout_ms": self.limits.element_timeout_ms,
                "max_navigation_retries": self.limits.max_navigation_retries,
            }
            NavigationService.navigate(page, target_url, nav_ctx)
            if nav_ctx.get("last_redirect_info"):
                redirect_info = TenantRedirectInfo(**nav_ctx["last_redirect_info"])
            history.append({"action": "navigate", "url": redact_url(page.url), "status": "ok"})

            # Wait briefly if form has dynamically rendered fields
            page.wait_for_load_state("domcontentloaded")
            total_steps = max(1, form.total_detected_steps)

            for step_num in range(1, total_steps + 1):
                has_cap, has_otp = _detect_live_captcha_or_otp(page)
                if has_cap or has_otp:
                    intervention_type = (
                        "captcha_and_otp" if (has_cap and has_otp) else ("captcha" if has_cap else "otp")
                    )
                    _mask_sensitive_inputs(page)
                    png = page.screenshot(full_page=False)
                    self._record_screenshot(evidence_refs, test_result, png, f"{scenario.scenario_id}_blocked")
                    final_url = redact_url(page.url)
                    page_title = page.title()
                    return self._finalize_result(
                        scenario=scenario,
                        execution_state="COMPLETED",
                        functional_outcome="INCONCLUSIVE",
                        outcome_classification="BLOCKED_REQUIRES_INTERVENTION",
                        actual_outcome=f"Blocked at step {step_num} due to {intervention_type} intervention requirement.",
                        submission_attempted=submission_attempted,
                        account_creation_confirmed="not_confirmed",
                        validation_errors=[],
                        affected_fields=[],
                        final_url=final_url,
                        page_title=page_title,
                        redirect_info=redirect_info,
                        intervention_required=True,
                        intervention_type=intervention_type,
                        telemetry=telemetry,
                        requests_log=requests_log,
                        responses_log=responses_log,
                        allowed_domains=project.allowed_domains,
                        evidence_refs=evidence_refs,
                        history=history,
                        started_at=started_at,
                    )

                step_fields = [f for f in form.fields if f.step_number == step_num]
                self._populate_step_fields(page, step_fields, scenario, history)

                if step_num < total_steps:
                    clicked_next = self._find_and_click_step_button(page, is_final=False, form=form)
                    history.append({"action": "next_step", "step": step_num, "clicked": clicked_next})
                    page.wait_for_timeout(200)

            # Final pre-submit CAPTCHA/OTP check
            has_cap, has_otp = _detect_live_captcha_or_otp(page)
            if has_cap or has_otp:
                intervention_type = (
                    "captcha_and_otp" if (has_cap and has_otp) else ("captcha" if has_cap else "otp")
                )
                _mask_sensitive_inputs(page)
                png = page.screenshot(full_page=False)
                self._record_screenshot(evidence_refs, test_result, png, f"{scenario.scenario_id}_blocked")
                return self._finalize_result(
                    scenario=scenario,
                    execution_state="COMPLETED",
                    functional_outcome="INCONCLUSIVE",
                    outcome_classification="BLOCKED_REQUIRES_INTERVENTION",
                    actual_outcome=f"Blocked before submission due to {intervention_type} challenge.",
                    submission_attempted=False,
                    account_creation_confirmed="not_confirmed",
                    validation_errors=[],
                    affected_fields=[],
                    final_url=redact_url(page.url),
                    page_title=page.title(),
                    redirect_info=redirect_info,
                    intervention_required=True,
                    intervention_type=intervention_type,
                    telemetry=telemetry,
                    requests_log=requests_log,
                    responses_log=responses_log,
                    allowed_domains=project.allowed_domains,
                    evidence_refs=evidence_refs,
                    history=history,
                    started_at=started_at,
                )

            pre_submit_url = page.url
            html5_before = _collect_html5_validity(page)
            _mask_sensitive_inputs(page)

            # Persist submission_attempted checkpoint immediately before final submit action
            if on_before_submit is not None:
                on_before_submit()

            # Submit form (browser native validation may prevent network submission)
            clicked_submit = self._find_and_click_step_button(page, is_final=True, form=form)
            submission_attempted = clicked_submit
            history.append({"action": "submit", "clicked": clicked_submit})
            page.wait_for_timeout(300)

            # Validate any post-submit navigation URL against SSRF/domain policy
            try:
                validate_target_url(
                    page.url,
                    allowed_domains=project.allowed_domains,
                    allow_local=allow_local,
                    allowed_tenant_subdomains=allowed_tenants,
                )
            except TargetValidationError as exc:
                raise BlockedTestError(f"Post-submit redirect blocked: {exc}") from exc

            _mask_sensitive_inputs(page)
            png = page.screenshot(full_page=False)
            self._record_screenshot(evidence_refs, test_result, png, f"{scenario.scenario_id}_final")

            html5_after = _collect_html5_validity(page)
            ui_info = _collect_ui_messages(page)
            final_url = redact_url(page.url)
            page_title = ui_info.get("title") or page.title()

            all_val_errors: list[AutoSignupValidationErrorItem] = []
            seen_err = set()
            for item in [*html5_after, *html5_before]:
                scrubbed_item = AutoSignupValidationErrorItem(
                    field=item.field,
                    message=str(scrub_scenario_secrets(item.message, scenario)),
                    source=item.source,
                )
                key = (scrubbed_item.field, scrubbed_item.message, scrubbed_item.source)
                if key not in seen_err:
                    seen_err.add(key)
                    all_val_errors.append(scrubbed_item)
            for ui_err in ui_info.get("errors") or []:
                msg = str(ui_err.get("message") or "").strip()
                if msg:
                    item = AutoSignupValidationErrorItem(
                        field=ui_err.get("field"),
                        message=str(scrub_scenario_secrets(msg, scenario)),
                        source="ui",
                    )
                    key = (item.field, item.message, item.source)
                    if key not in seen_err:
                        seen_err.add(key)
                        all_val_errors.append(item)

            # Check post-submit CAPTCHA/OTP
            post_cap, post_otp = _detect_live_captcha_or_otp(page)
            if post_cap or post_otp:
                intervention_type = (
                    "captcha_and_otp" if (post_cap and post_otp) else ("captcha" if post_cap else "otp")
                )
                return self._finalize_result(
                    scenario=scenario,
                    execution_state="COMPLETED",
                    functional_outcome="INCONCLUSIVE",
                    outcome_classification="BLOCKED_REQUIRES_INTERVENTION",
                    actual_outcome=f"Post-submit {intervention_type} verification required.",
                    submission_attempted=submission_attempted,
                    account_creation_confirmed="not_confirmed",
                    validation_errors=all_val_errors,
                    affected_fields=[e.field for e in all_val_errors if e.field],
                    final_url=final_url,
                    page_title=page_title,
                    redirect_info=redirect_info,
                    intervention_required=True,
                    intervention_type=intervention_type,
                    telemetry=telemetry,
                    requests_log=requests_log,
                    responses_log=responses_log,
                    allowed_domains=project.allowed_domains,
                    evidence_refs=evidence_refs,
                    history=history,
                    started_at=started_at,
                )

            body_low = str(ui_info.get("bodyText") or "").lower()
            err_text_low = " ".join(e.message.lower() for e in all_val_errors)
            combined_low = f"{body_low} {err_text_low}"

            post_responses = [r for r in responses_log if r.get("method") == "POST"]
            has_409 = any(r.get("status") == 409 for r in post_responses)
            has_4xx_val = any(r.get("status") in (400, 422) for r in post_responses)
            has_5xx = any((r.get("status") or 0) >= 500 for r in post_responses)
            has_2xx = any(200 <= (r.get("status") or 0) < 300 for r in post_responses)

            is_duplicate_evidence = has_409 or any(p in combined_low for p in _DUPLICATE_ACCOUNT_PATTERNS)
            has_success_text = any(p in body_low for p in _SUCCESS_TEXT_PATTERNS)
            url_changed_away_from_signup = (
                page.url != pre_submit_url and "signup" not in urlparse(page.url).path.lower()
            )
            affected_fields = list(dict.fromkeys(e.field for e in all_val_errors if e.field))

            if is_duplicate_evidence and not has_5xx:
                return self._finalize_result(
                    scenario=scenario,
                    execution_state="COMPLETED",
                    functional_outcome=(
                        "PASSED" if scenario.outcome_classification == "EXPECTED_DUPLICATE_REJECTION" else "FAILED"
                    ),
                    outcome_classification="EXPECTED_DUPLICATE_REJECTION",
                    actual_outcome="Duplicate account rejection detected from explicit application evidence.",
                    submission_attempted=submission_attempted,
                    account_creation_confirmed="not_confirmed",
                    validation_errors=all_val_errors,
                    affected_fields=affected_fields,
                    final_url=final_url,
                    page_title=page_title,
                    redirect_info=redirect_info,
                    intervention_required=False,
                    intervention_type=None,
                    telemetry=telemetry,
                    requests_log=requests_log,
                    responses_log=responses_log,
                    allowed_domains=project.allowed_domains,
                    evidence_refs=evidence_refs,
                    history=history,
                    started_at=started_at,
                )

            if scenario.category == "negative":
                has_validation = bool(all_val_errors) or has_4xx_val
                if has_validation and not (has_success_text or url_changed_away_from_signup):
                    return self._finalize_result(
                        scenario=scenario,
                        execution_state="COMPLETED",
                        functional_outcome="PASSED",
                        outcome_classification="EXPECTED_VALIDATION_ERROR",
                        actual_outcome=f"Validation prevented/rejected invalid input ({len(all_val_errors)} message(s)).",
                        submission_attempted=submission_attempted,
                        account_creation_confirmed="not_confirmed",
                        validation_errors=all_val_errors,
                        affected_fields=affected_fields,
                        final_url=final_url,
                        page_title=page_title,
                        redirect_info=redirect_info,
                        intervention_required=False,
                        intervention_type=None,
                        telemetry=telemetry,
                        requests_log=requests_log,
                        responses_log=responses_log,
                        allowed_domains=project.allowed_domains,
                        evidence_refs=evidence_refs,
                        history=history,
                        started_at=started_at,
                    )
                if has_5xx:
                    return self._finalize_result(
                        scenario=scenario,
                        execution_state="COMPLETED",
                        functional_outcome="INCONCLUSIVE",
                        outcome_classification="INCONCLUSIVE",
                        actual_outcome="Server returned 5xx error without clear validation feedback.",
                        submission_attempted=submission_attempted,
                        account_creation_confirmed="unknown",
                        validation_errors=all_val_errors,
                        affected_fields=affected_fields,
                        final_url=final_url,
                        page_title=page_title,
                        redirect_info=redirect_info,
                        intervention_required=False,
                        intervention_type=None,
                        telemetry=telemetry,
                        requests_log=requests_log,
                        responses_log=responses_log,
                        allowed_domains=project.allowed_domains,
                        evidence_refs=evidence_refs,
                        history=history,
                        started_at=started_at,
                    )
                return self._finalize_result(
                    scenario=scenario,
                    execution_state="COMPLETED",
                    functional_outcome="FAILED",
                    outcome_classification="EXPECTED_SUCCESS" if (has_success_text or url_changed_away_from_signup) else "INCONCLUSIVE",
                    actual_outcome="Negative scenario did not produce expected validation rejection.",
                    submission_attempted=submission_attempted,
                    account_creation_confirmed="confirmed" if (has_success_text or url_changed_away_from_signup) else "unknown",
                    validation_errors=all_val_errors,
                    affected_fields=affected_fields,
                    final_url=final_url,
                    page_title=page_title,
                    redirect_info=redirect_info,
                    intervention_required=False,
                    intervention_type=None,
                    telemetry=telemetry,
                    requests_log=requests_log,
                    responses_log=responses_log,
                    allowed_domains=project.allowed_domains,
                    evidence_refs=evidence_refs,
                    history=history,
                    started_at=started_at,
                )

            # Positive scenario verification
            if has_5xx:
                return self._finalize_result(
                    scenario=scenario,
                    execution_state="COMPLETED",
                    functional_outcome="INCONCLUSIVE",
                    outcome_classification="INCONCLUSIVE",
                    actual_outcome="Server returned 5xx error during signup; outcome is inconclusive.",
                    submission_attempted=submission_attempted,
                    account_creation_confirmed="unknown",
                    validation_errors=all_val_errors,
                    affected_fields=affected_fields,
                    final_url=final_url,
                    page_title=page_title,
                    redirect_info=redirect_info,
                    intervention_required=False,
                    intervention_type=None,
                    telemetry=telemetry,
                    requests_log=requests_log,
                    responses_log=responses_log,
                    allowed_domains=project.allowed_domains,
                    evidence_refs=evidence_refs,
                    history=history,
                    started_at=started_at,
                )

            if all_val_errors or has_4xx_val:
                return self._finalize_result(
                    scenario=scenario,
                    execution_state="COMPLETED",
                    functional_outcome="FAILED",
                    outcome_classification="EXPECTED_VALIDATION_ERROR",
                    actual_outcome=f"Positive signup failed validation ({len(all_val_errors)} error(s)).",
                    submission_attempted=submission_attempted,
                    account_creation_confirmed="not_confirmed",
                    validation_errors=all_val_errors,
                    affected_fields=affected_fields,
                    final_url=final_url,
                    page_title=page_title,
                    redirect_info=redirect_info,
                    intervention_required=False,
                    intervention_type=None,
                    telemetry=telemetry,
                    requests_log=requests_log,
                    responses_log=responses_log,
                    allowed_domains=project.allowed_domains,
                    evidence_refs=evidence_refs,
                    history=history,
                    started_at=started_at,
                )

            if (has_success_text or url_changed_away_from_signup) and not has_5xx:
                return self._finalize_result(
                    scenario=scenario,
                    execution_state="COMPLETED",
                    functional_outcome="PASSED",
                    outcome_classification="EXPECTED_SUCCESS",
                    actual_outcome="Positive signup succeeded with confirmed success state/redirect.",
                    submission_attempted=submission_attempted,
                    account_creation_confirmed="confirmed",
                    validation_errors=[],
                    affected_fields=[],
                    final_url=final_url,
                    page_title=page_title,
                    redirect_info=redirect_info,
                    intervention_required=False,
                    intervention_type=None,
                    telemetry=telemetry,
                    requests_log=requests_log,
                    responses_log=responses_log,
                    allowed_domains=project.allowed_domains,
                    evidence_refs=evidence_refs,
                    history=history,
                    started_at=started_at,
                )

            return self._finalize_result(
                scenario=scenario,
                execution_state="COMPLETED",
                functional_outcome="INCONCLUSIVE",
                outcome_classification="INCONCLUSIVE",
                actual_outcome=(
                    "Server returned 5xx error during signup."
                    if has_5xx
                    else ("HTTP 2xx observed without explicit signup confirmation." if has_2xx else "No explicit signup confirmation observed.")
                ),
                submission_attempted=submission_attempted,
                account_creation_confirmed="unknown",
                validation_errors=all_val_errors,
                affected_fields=affected_fields,
                final_url=final_url,
                page_title=page_title,
                redirect_info=redirect_info,
                intervention_required=False,
                intervention_type=None,
                telemetry=telemetry,
                requests_log=requests_log,
                responses_log=responses_log,
                allowed_domains=project.allowed_domains,
                evidence_refs=evidence_refs,
                history=history,
                started_at=started_at,
            )

        except (BlockedTestError, InfrastructureTestError) as exc:
            error_details = str(scrub_scenario_secrets(str(exc), scenario))
            return self._finalize_result(
                scenario=scenario,
                execution_state="EXECUTION_ERROR",
                functional_outcome="INCONCLUSIVE",
                outcome_classification="INCONCLUSIVE",
                actual_outcome=f"Execution blocked/interrupted: {error_details}",
                submission_attempted=submission_attempted,
                account_creation_confirmed="not_confirmed",
                validation_errors=[],
                affected_fields=[],
                final_url=redact_url(page.url) if page else final_url,
                page_title=page_title,
                redirect_info=redirect_info,
                intervention_required=False,
                intervention_type=None,
                telemetry=telemetry,
                requests_log=requests_log,
                responses_log=responses_log,
                allowed_domains=project.allowed_domains,
                evidence_refs=evidence_refs,
                history=history,
                started_at=started_at,
                error_details=error_details,
            )
        except Exception as exc:
            error_details = str(scrub_scenario_secrets(str(exc), scenario))
            return self._finalize_result(
                scenario=scenario,
                execution_state="EXECUTION_ERROR",
                functional_outcome="FAILED",
                outcome_classification="INCONCLUSIVE",
                actual_outcome=f"Unexpected execution error: {error_details}",
                submission_attempted=submission_attempted,
                account_creation_confirmed="unknown",
                validation_errors=[],
                affected_fields=[],
                final_url=redact_url(page.url) if page else final_url,
                page_title=page_title,
                redirect_info=redirect_info,
                intervention_required=False,
                intervention_type=None,
                telemetry=telemetry,
                requests_log=requests_log,
                responses_log=responses_log,
                allowed_domains=project.allowed_domains,
                evidence_refs=evidence_refs,
                history=history,
                started_at=started_at,
                error_details=error_details,
            )
        finally:
            if context is not None:
                ctx_mgr.finalize_and_close(context)
            if owns_browser:
                bm.close()

    def _record_screenshot(
        self,
        evidence_refs: list[dict[str, Any]],
        test_result: TestResult | None,
        png_bytes: bytes,
        label: str,
    ) -> None:
        if self.evidence_collector is not None and test_result is not None:
            art = self.evidence_collector.save_screenshot(test_result, png_bytes, label=label)
            evidence_refs.append(
                {
                    "artifact_type": "screenshot",
                    "label": label,
                    "file_path": art.file_path,
                    "size_bytes": len(png_bytes),
                    "sensitive_inputs_masked": True,
                    "binary_artifacts_redacted": False,
                }
            )
        else:
            evidence_refs.append(
                {
                    "artifact_type": "screenshot",
                    "label": label,
                    "size_bytes": len(png_bytes),
                    "sensitive_inputs_masked": True,
                    "binary_artifacts_redacted": False,
                }
            )

    @staticmethod
    def _finalize_result(
        *,
        scenario: AutoSignupScenario,
        execution_state: str,
        functional_outcome: str,
        outcome_classification: str,
        actual_outcome: str,
        submission_attempted: bool,
        account_creation_confirmed: str,
        validation_errors: list[AutoSignupValidationErrorItem],
        affected_fields: list[str],
        final_url: str | None,
        page_title: str | None,
        redirect_info: TenantRedirectInfo | None,
        intervention_required: bool,
        intervention_type: str | None,
        telemetry: TelemetryCollector,
        requests_log: list[dict[str, Any]],
        responses_log: list[dict[str, Any]],
        allowed_domains: list[str] | None,
        evidence_refs: list[dict[str, Any]],
        history: list[dict[str, Any]],
        started_at,
        error_details: str | None = None,
    ) -> AutoSignupExecutionResult:
        correlate_js_errors_with_api_requests(
            telemetry.console_errors,
            requests_log,
            responses_log,
            telemetry.network_errors,
            allowed_domains=allowed_domains,
        )
        req_ids = [r["request_id"] for r in requests_log if r.get("request_id")]
        return AutoSignupExecutionResult(
            scenario_id=scenario.scenario_id,
            dataset_id=scenario.dataset_id,
            execution_state=execution_state,  # type: ignore[arg-type]
            functional_outcome=functional_outcome,  # type: ignore[arg-type]
            outcome_classification=outcome_classification,  # type: ignore[arg-type]
            expected_outcome=str(scrub_scenario_secrets(scenario.expected_outcome, scenario)),
            actual_outcome=str(scrub_scenario_secrets(actual_outcome, scenario)),
            submission_attempted=submission_attempted,
            account_creation_confirmed=account_creation_confirmed,  # type: ignore[arg-type]
            validation_errors=[
                AutoSignupValidationErrorItem(
                    field=ve.field,
                    message=str(scrub_scenario_secrets(ve.message, scenario)),
                    source=ve.source,
                )
                for ve in validation_errors
            ],
            affected_fields=affected_fields,
            final_url=str(scrub_scenario_secrets(final_url, scenario)) if final_url else None,
            page_title=str(scrub_scenario_secrets(page_title, scenario)) if page_title else None,
            redirect_info=redirect_info,
            intervention_required=intervention_required,
            intervention_type=intervention_type,  # type: ignore[arg-type]
            console_summary={
                "total_events": len(telemetry.console_errors),
                "errors": scrub_scenario_secrets(telemetry.console_errors, scenario),
            },
            network_summary={
                "captured_requests": len(requests_log),
                "captured_responses": len(responses_log),
                "network_errors": scrub_scenario_secrets(telemetry.network_errors, scenario),
            },
            request_correlation_ids=req_ids,
            evidence_references=scrub_scenario_secrets(evidence_refs, scenario),
            execution_history=scrub_scenario_secrets(history, scenario),
            started_at=started_at,
            finished_at=utc_now(),
            error_details=str(scrub_scenario_secrets(error_details, scenario)) if error_details else None,
        )
