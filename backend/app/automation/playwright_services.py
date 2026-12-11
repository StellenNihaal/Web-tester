import logging
import random
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import urljoin

from playwright.sync_api import (
    Error as PlaywrightError,
    Frame,
    Locator,
    Page,
    TimeoutError as PlaywrightTimeoutError,
)

from app.automation.browser_engine import BrowserManager
from app.config import settings
from app.security.target_validation import (
    TargetValidationError,
    extract_tenant_redirect_info,
    validate_target_url,
)

logger = logging.getLogger(__name__)

_TRANSIENT_ERROR_MARKERS = (
    "timeout",
    "timed out",
    "err_timed_out",
    "err_connection_reset",
    "err_network_changed",
    "err_aborted",
    "navigation interrupted",
    "partially loaded",
    "execution context was destroyed",
    "frame was detached",
)
_INFRA_ERROR_MARKERS = (
    "target page, context or browser has been closed",
    "browser has been closed",
    "browser disconnected",
    "executable doesn't exist",
    "failed to launch",
    "broken pipe",
    "page crashed",
    "page closed unexpectedly",
)
_NETWORK_BLOCK_MARKERS = (
    "err_name_not_resolved",
    "err_connection_refused",
    "err_cert_",
    "err_ssl_",
    "tls",
    "ssl",
    "econnrefused",
)
_MOBILE_SELECTOR_HINTS = ("mobile-menu", "mobile_menu", "hamburger", "drawer-toggle", "mobile-nav")


class BlockedTestError(Exception):
    """Raised when a test cannot proceed due to navigation, auth, locator, or viewport prerequisite."""


class InfrastructureTestError(Exception):
    """Raised when Playwright browser, context, or worker infrastructure fails."""


@dataclass(frozen=True)
class ClassifiedError:
    category: str  # FAILED | BLOCKED | INFRASTRUCTURE_ERROR
    code: str
    is_transient: bool
    is_infrastructure: bool
    message: str
    original_type: str

    @property
    def detailed_category(self) -> str:
        """Return the granular classification code."""
        return self.code


def compute_backoff_seconds(
    attempt: int,
    *,
    base_s: float = 0.5,
    max_s: float = 8.0,
    retry_after_header: str | None = None,
) -> float:
    """Compute bounded exponential backoff with jitter, honoring numeric Retry-After when present."""
    if retry_after_header:
        try:
            ra = float(retry_after_header.strip())
            if ra > 0:
                return min(max_s, ra)
        except ValueError:
            pass
    exp = min(max_s, base_s * (2 ** max(0, attempt)))
    jitter = random.uniform(0.0, min(0.5, exp * 0.25))
    return min(max_s, exp + jitter)


class ErrorClassifier:
    """Classifies Playwright and execution exceptions while preserving original diagnostics."""

    @staticmethod
    def classify(exc: BaseException) -> ClassifiedError:
        msg = str(exc)
        low = msg.lower()
        orig_type = type(exc).__name__

        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            return ClassifiedError(
                category="INFRASTRUCTURE_ERROR",
                code="browser_infrastructure_failure",
                is_transient=False,
                is_infrastructure=True,
                message=msg or "Worker interrupted.",
                original_type=orig_type,
            )
        if isinstance(exc, InfrastructureTestError) or any(m in low for m in _INFRA_ERROR_MARKERS):
            return ClassifiedError(
                category="INFRASTRUCTURE_ERROR",
                code="browser_infrastructure_failure",
                is_transient=False,
                is_infrastructure=True,
                message=msg,
                original_type=orig_type,
            )
        if isinstance(exc, ValueError) and (
            "unsupported action" in low
            or "missing a valid selector" in low
            or "requires a valid" in low
        ):
            return ClassifiedError(
                category="BLOCKED",
                code="test_definition_error",
                is_transient=False,
                is_infrastructure=False,
                message=msg,
                original_type=orig_type,
            )
        if isinstance(exc, AssertionError):
            is_js = "console errors detected" in low or "javascript error" in low or "pageerror" in low
            return ClassifiedError(
                category="FAILED",
                code="application_javascript_error" if is_js else "assertion_failed",
                is_transient=False,
                is_infrastructure=False,
                message=msg,
                original_type=orig_type,
            )
        if "captcha" in low or "recaptcha" in low or "hcaptcha" in low or "turnstile" in low:
            return ClassifiedError(
                category="BLOCKED",
                code="captcha_intervention_required",
                is_transient=False,
                is_infrastructure=False,
                message=msg,
                original_type=orig_type,
            )
        if "http 401" in low or "http 403" in low or "authentication/authorization required" in low:
            return ClassifiedError(
                category="BLOCKED",
                code="authentication_required",
                is_transient=False,
                is_infrastructure=False,
                message=msg,
                original_type=orig_type,
            )
        if "third-party" in low or "third_party" in low:
            return ClassifiedError(
                category="BLOCKED",
                code="third_party_resource_failure",
                is_transient=False,
                is_infrastructure=False,
                message=msg,
                original_type=orig_type,
            )
        if "ambiguous locator" in low or "strict mode violation" in low:
            return ClassifiedError(
                category="BLOCKED",
                code="multiple_matching_elements",
                is_transient=False,
                is_infrastructure=False,
                message=msg,
                original_type=orig_type,
            )
        if "is visible but covered by" in low or "intercepts pointer events" in low or "element covered" in low:
            return ClassifiedError(
                category="BLOCKED",
                code="element_covered",
                is_transient=False,
                is_infrastructure=False,
                message=msg,
                original_type=orig_type,
            )
        if "is visible but disabled" in low or "element disabled" in low:
            return ClassifiedError(
                category="BLOCKED",
                code="element_disabled",
                is_transient=False,
                is_infrastructure=False,
                message=msg,
                original_type=orig_type,
            )
        if (
            "exists in dom but is not visible" in low
            or "exists in dom but is hidden" in low
            or "viewport mismatch" in low
            or "became detached" in low
            or "detached from dom" in low
        ):
            return ClassifiedError(
                category="BLOCKED",
                code="element_hidden",
                is_transient=False,
                is_infrastructure=False,
                message=msg,
                original_type=orig_type,
            )
        if "does not exist in dom" in low or "element not found" in low:
            return ClassifiedError(
                category="BLOCKED",
                code="element_not_found",
                is_transient=True,
                is_infrastructure=False,
                message=msg,
                original_type=orig_type,
            )
        if "missing a valid selector" in low or "requires a valid 'file_path'" in low or "test definition" in low:
            return ClassifiedError(
                category="BLOCKED",
                code="test_definition_error",
                is_transient=False,
                is_infrastructure=False,
                message=msg,
                original_type=orig_type,
            )
        if any(m in low for m in _NETWORK_BLOCK_MARKERS) or "network/dns/tls error" in low or "transient http " in low:
            return ClassifiedError(
                category="BLOCKED",
                code="network_failure",
                is_transient="transient http" in low,
                is_infrastructure=False,
                message=msg,
                original_type=orig_type,
            )
        if (
            isinstance(exc, PlaywrightTimeoutError)
            or "page.goto" in low
            or "overall test timeout" in low
            or "redirect loop" in low
            or "timeout" in low
            or "timed out" in low
        ):
            return ClassifiedError(
                category="BLOCKED",
                code="navigation_timeout",
                is_transient=True,
                is_infrastructure=False,
                message=msg,
                original_type=orig_type,
            )
        if "frame was detached" in low or "frame detached" in low or "execution context was destroyed" in low:
            return ClassifiedError(
                category="BLOCKED",
                code="element_hidden",
                is_transient=True,
                is_infrastructure=False,
                message=msg,
                original_type=orig_type,
            )
        if isinstance(exc, ValueError):
            return ClassifiedError(
                category="BLOCKED",
                code="test_definition_error",
                is_transient=False,
                is_infrastructure=False,
                message=msg,
                original_type=orig_type,
            )
        return ClassifiedError(
            category="INCONCLUSIVE",
            code="inconclusive_error",
            is_transient=any(m in low for m in _TRANSIENT_ERROR_MARKERS),
            is_infrastructure=False,
            message=msg,
            original_type=orig_type,
        )


class NavigationService:
    """Resilient page navigation using domcontentloaded/load + explicit readiness checks."""

    @staticmethod
    def _check_partial_page_load(page: Page) -> None:
        try:
            ready_info = page.evaluate(
                """() => {
                    const body = document.body;
                    if (!body) return { hasBody: false, textLen: 0, childCount: 0 };
                    return {
                        hasBody: true,
                        textLen: (body.innerText || '').trim().length,
                        childCount: body.children ? body.children.length : 0,
                    };
                }"""
            )
            if not ready_info.get("hasBody") or (
                ready_info.get("textLen", 0) == 0 and ready_info.get("childCount", 0) == 0
            ):
                raise BlockedTestError(
                    f"Page at '{page.url}' loaded partially with an empty document body."
                )
        except BlockedTestError:
            raise
        except Exception:
            pass

    @classmethod
    def navigate(
        cls,
        page: Page,
        target_url: str,
        ctx: dict[str, Any],
        *,
        wait_until: str = "domcontentloaded",
        ready_selector: str | None = None,
        ready_check: str | None = None,
        retry_log: list[dict[str, Any]] | None = None,
    ) -> None:
        nav_timeout = int(ctx.get("navigation_timeout_ms") or settings.NAVIGATION_TIMEOUT_MS)
        elem_timeout = int(ctx.get("element_timeout_ms") or settings.ELEMENT_TIMEOUT_MS)
        max_retries = min(2, int(ctx.get("max_navigation_retries", settings.MAX_NAVIGATION_RETRIES)))
        effective_wait = "load" if wait_until == "load" else "domcontentloaded"
        allowed_tenants = ctx.get("allowed_tenant_subdomains")
        last_exc: Exception | None = None
        retry_after_val: str | None = None

        for attempt in range(max_retries + 1):
            retry_after_val = None
            hop_validation_error: TargetValidationError | None = None
            observed_hops: list[str] = [target_url]

            def _on_redirect_response(resp) -> None:
                nonlocal hop_validation_error
                if hop_validation_error is not None:
                    return
                try:
                    if 300 <= resp.status < 400:
                        loc = resp.headers.get("location")
                        if loc:
                            next_url = urljoin(resp.url, loc)
                            observed_hops.append(next_url)
                            validate_target_url(
                                next_url,
                                allowed_domains=ctx["allowed_domains"],
                                allow_local=ctx["allow_local"],
                                allowed_tenant_subdomains=allowed_tenants,
                            )
                except TargetValidationError as exc:
                    hop_validation_error = exc
                except Exception:
                    pass

            try:
                validate_target_url(
                    target_url,
                    allowed_domains=ctx["allowed_domains"],
                    allow_local=ctx["allow_local"],
                    allowed_tenant_subdomains=allowed_tenants,
                )
                page.on("response", _on_redirect_response)
                try:
                    response = page.goto(
                        target_url,
                        wait_until=effective_wait,
                        timeout=nav_timeout,
                    )
                finally:
                    try:
                        page.remove_listener("response", _on_redirect_response)
                    except Exception:
                        pass

                if hop_validation_error is not None:
                    raise hop_validation_error

                # Validate every request in Playwright's redirected_from chain
                if response is not None:
                    chain_urls: list[str] = []
                    cur_req = response.request
                    while cur_req is not None:
                        chain_urls.append(cur_req.url)
                        cur_req = cur_req.redirected_from
                    chain_urls.reverse()
                    for hop_url in chain_urls:
                        validate_target_url(
                            hop_url,
                            allowed_domains=ctx["allowed_domains"],
                            allow_local=ctx["allow_local"],
                            allowed_tenant_subdomains=allowed_tenants,
                        )
                        if hop_url not in observed_hops:
                            observed_hops.append(hop_url)

                validate_target_url(
                    page.url,
                    allowed_domains=ctx["allowed_domains"],
                    allow_local=ctx["allow_local"],
                    allowed_tenant_subdomains=allowed_tenants,
                )
                ctx["last_redirect_info"] = extract_tenant_redirect_info(
                    target_url,
                    page.url,
                    allowed_domains=ctx["allowed_domains"],
                    allowed_tenant_subdomains=allowed_tenants,
                    redirect_chain=observed_hops,
                )
                if response is not None and response.status >= 400:
                    status = response.status
                    try:
                        retry_after_val = response.header_value("retry-after")
                    except Exception:
                        retry_after_val = None
                    if status in (401, 403):
                        raise BlockedTestError(
                            f"Navigation to '{target_url}' blocked with HTTP {status} (authentication/authorization required)."
                        )
                    if status in (429, 502, 503, 504):
                        raise BlockedTestError(
                            f"Transient HTTP {status} navigating to '{target_url}'."
                        )
                    if status >= 500 or status == 404:
                        raise BlockedTestError(
                            f"Navigation to '{target_url}' returned unsuccessful HTTP {status}."
                        )

                cls._check_partial_page_load(page)

                if ready_selector:
                    page.locator(ready_selector).first.wait_for(state="visible", timeout=elem_timeout)
                if ready_check:
                    page.wait_for_function(ready_check, timeout=elem_timeout)

                if attempt > 0 and retry_log is not None:
                    retry_log.append(
                        {
                            "action": "navigate",
                            "target": target_url,
                            "original_failure": str(last_exc) if last_exc else None,
                            "retry_attempt": attempt,
                            "retry_outcome": "succeeded",
                            "final_status": "passed",
                        }
                    )
                return
            except Exception as exc:
                if hop_validation_error is not None:
                    raise BlockedTestError(str(hop_validation_error)) from hop_validation_error
                last_exc = exc
                classified = ErrorClassifier.classify(exc)
                if classified.is_infrastructure:
                    raise InfrastructureTestError(classified.message) from exc
                if classified.code == "network_failure" and not classified.is_transient:
                    raise BlockedTestError(
                        f"Network/DNS/TLS error navigating to '{target_url}': {exc}"
                    ) from exc
                low_err = str(exc).lower()
                is_retryable_http = "transient http " in low_err
                if isinstance(exc, BlockedTestError) and "partially" not in low_err and not is_retryable_http:
                    raise
                can_retry = attempt < max_retries and (
                    classified.is_transient or "partially" in low_err or is_retryable_http
                )
                if retry_log is not None and attempt > 0:
                    retry_log.append(
                        {
                            "action": "navigate",
                            "target": target_url,
                            "original_failure": str(last_exc),
                            "retry_attempt": attempt,
                            "retry_outcome": "retrying" if can_retry else "failed",
                            "final_status": "retrying" if can_retry else "blocked",
                        }
                    )
                if can_retry:
                    delay_ms = int(
                        compute_backoff_seconds(attempt, retry_after_header=retry_after_val) * 1000
                    )
                    page.wait_for_timeout(delay_ms)
                    continue
                if isinstance(exc, BlockedTestError):
                    raise
                raise BlockedTestError(str(exc)) from exc


class LocatorService:
    """Multi-strategy locator resolution with strict checks, iframe fallback, viewport awareness, and self-healing."""

    @staticmethod
    def build_locator_from_spec(root: Page | Frame, step: dict[str, Any]) -> tuple[Locator | None, str]:
        """Priority: role -> label -> placeholder -> test_id -> exact text -> CSS -> XPath."""
        if step.get("role"):
            role_name = str(step["role"])
            acc_name = step.get("name") or step.get("accessible_name")
            loc = root.get_by_role(role_name, name=acc_name) if acc_name else root.get_by_role(role_name)
            return loc, f"role={role_name}"
        if step.get("label"):
            lbl = str(step["label"])
            return root.get_by_label(lbl), f"label={lbl}"
        if step.get("placeholder"):
            ph = str(step["placeholder"])
            return root.get_by_placeholder(ph), f"placeholder={ph}"
        if step.get("test_id"):
            tid = str(step["test_id"])
            return root.get_by_test_id(tid), f"test_id={tid}"
        if step.get("text") and not step.get("selector"):
            txt = str(step["text"])
            loc = root.get_by_text(txt, exact=True)
            if loc.count() == 0:
                loc = root.get_by_text(txt)
            return loc, f"text={txt}"
        if step.get("selector"):
            sel = str(step["selector"])
            return root.locator(sel), sel
        if step.get("xpath"):
            xp = str(step["xpath"])
            return root.locator(f"xpath={xp}"), f"xpath={xp}"
        return None, ""

    @staticmethod
    def _select_unique_match(loc: Locator, desc: str) -> Locator:
        """Verify uniqueness; reject ambiguous duplicate visible controls instead of blindly clicking .first."""
        count = loc.count()
        if count <= 1:
            return loc.first
        visible_indices: list[int] = []
        for i in range(min(count, 10)):
            try:
                if loc.nth(i).is_visible():
                    visible_indices.append(i)
            except Exception:
                pass
        if len(visible_indices) == 1:
            return loc.nth(visible_indices[0])
        if len(visible_indices) > 1:
            raise BlockedTestError(
                f"Ambiguous locator '{desc}' matched {len(visible_indices)} distinct visible elements (strict mode check)."
            )
        return loc.first

    @staticmethod
    def attempt_self_heal(
        page: Page,
        step: dict[str, Any],
        original_desc: str,
        ctx: dict[str, Any],
    ) -> tuple[Locator, str] | None:
        """Inspect DOM and heal only when a high-confidence unique semantic match exists."""
        target_hint = " ".join(
            str(x)
            for x in (
                step.get("target_description"),
                step.get("name"),
                step.get("accessible_name"),
                step.get("label"),
                step.get("text"),
                step.get("placeholder"),
                step.get("selector"),
            )
            if x
        ).lower()
        tokens = [
            t
            for t in "".join(c if c.isalnum() else " " for c in target_hint).split()
            if len(t) >= 3 and t not in {"button", "input", "submit", "click", "btn", "the"}
        ]
        if not tokens:
            return None

        action = str(step.get("action") or "")
        expects_input = action in {"fill", "type", "clear", "select", "select_option", "check", "uncheck"}
        try:
            candidates = page.evaluate(
                """() => Array.from(
                    document.querySelectorAll('button, a, input, select, textarea, [role="button"], [role="link"], [data-testid]')
                ).slice(0, 120).map(el => ({
                    tag: el.tagName.toLowerCase(),
                    role: el.getAttribute('role') || (el.tagName.toLowerCase() === 'button' ? 'button' : el.tagName.toLowerCase() === 'a' ? 'link' : ''),
                    text: (el.innerText || el.textContent || el.getAttribute('value') || '').trim().slice(0, 100),
                    aria: el.getAttribute('aria-label') || '',
                    placeholder: el.getAttribute('placeholder') || '',
                    id: el.getAttribute('id') || '',
                    name: el.getAttribute('name') || '',
                    testId: el.getAttribute('data-testid') || el.getAttribute('data-test-id') || '',
                    visible: !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length)
                }))"""
            )
        except Exception:
            return None

        scored: list[tuple[float, dict[str, Any]]] = []
        for cand in candidates:
            if not cand.get("visible"):
                continue
            is_input_cand = cand["tag"] in {"input", "select", "textarea"}
            if expects_input != is_input_cand:
                continue
            hay = f"{cand['text']} {cand['aria']} {cand['placeholder']} {cand['id']} {cand['name']} {cand['testId']}".lower()
            hits = sum(1 for tok in tokens if tok in hay)
            score = hits / max(len(tokens), 1)
            if score >= 0.75:
                scored.append((score, cand))

        if len(scored) != 1:
            return None

        best_score, best = scored[0]
        healed_sel = None
        if best["testId"]:
            healed_loc = page.get_by_test_id(best["testId"])
            healed_sel = f"test_id={best['testId']}"
        elif best["id"]:
            healed_sel = f"#{best['id']}"
            healed_loc = page.locator(healed_sel)
        elif best["aria"]:
            healed_loc = page.get_by_label(best["aria"])
            healed_sel = f"label={best['aria']}"
        else:
            return None

        if healed_loc.count() != 1:
            return None

        healing_log = ctx.get("healing_log")
        if isinstance(healing_log, list):
            healing_log.append(
                {
                    "action": action,
                    "original_locator": original_desc,
                    "healed_locator": healed_sel,
                    "confidence": round(best_score, 2),
                }
            )
        return healed_loc.first, healed_sel

    @classmethod
    def resolve_locator(
        cls, page: Page, step: dict[str, Any], ctx: dict[str, Any]
    ) -> tuple[Locator, str]:
        active_frame: Frame | None = ctx.get("active_frame")
        root: Page | Frame = active_frame if active_frame is not None else page

        loc, desc = cls.build_locator_from_spec(root, step)
        if loc is not None and loc.count() > 0:
            return cls._select_unique_match(loc, desc), desc

        for alt in step.get("alternative_selectors") or []:
            if not alt:
                continue
            alt_loc = root.locator(str(alt))
            if alt_loc.count() > 0:
                return cls._select_unique_match(alt_loc, str(alt)), str(alt)

        for frame in page.frames:
            if frame == page.main_frame:
                continue
            f_loc, f_desc = cls.build_locator_from_spec(frame, step)
            if f_loc is not None and f_loc.count() > 0:
                return cls._select_unique_match(f_loc, f_desc), f"{f_desc} (iframe)"

        if step.get("allow_self_heal", True) and desc:
            healed = cls.attempt_self_heal(page, step, desc, ctx)
            if healed is not None:
                return healed

        if loc is not None:
            return loc.first, desc
        raise BlockedTestError(f"Step '{step.get('action')}' is missing a valid selector or locator.")

    @staticmethod
    def check_viewport_hidden_mobile(page: Page, locator: Locator, selector_desc: str) -> None:
        vp = page.viewport_size or {}
        vp_w = vp.get("width", 1280)
        lower_sel = selector_desc.lower()
        if vp_w >= 1024 and any(hint in lower_sel for hint in _MOBILE_SELECTOR_HINTS):
            try:
                if locator.count() > 0 and not locator.is_visible():
                    desktop_nav_visible = page.locator("nav:visible, header a:visible").count() > 0
                    if desktop_nav_visible:
                        raise BlockedTestError(
                            f"Viewport mismatch: '{selector_desc}' exists in DOM but is hidden at desktop "
                            f"viewport {vp_w}x{vp.get('height', 720)} while desktop navigation is visible."
                        )
            except BlockedTestError:
                raise
            except Exception:
                pass

    @staticmethod
    def inspect_element_diagnostics(locator: Locator, desc: str) -> dict[str, Any]:
        """Collect non-invasive CSS, ancestor, bounding-box, and overlay diagnostics for a locator."""
        try:
            diag = locator.evaluate(
                """(el) => {
                    const rect = el.getBoundingClientRect();
                    const cs = window.getComputedStyle(el);
                    let hiddenAncestor = null;
                    let cur = el;
                    while (cur && cur !== document.documentElement) {
                        const acs = window.getComputedStyle(cur);
                        if (acs.display === 'none' || acs.visibility === 'hidden' || parseFloat(acs.opacity) === 0 || cur.hasAttribute('hidden')) {
                            hiddenAncestor = {
                                tag: cur.tagName.toLowerCase(),
                                id: cur.id || null,
                                class: typeof cur.className === 'string' ? cur.className.slice(0, 80) : null,
                                display: acs.display,
                                visibility: acs.visibility,
                                opacity: acs.opacity,
                                x_show: cur.getAttribute('x-show') || null,
                                hidden_attr: cur.hasAttribute('hidden')
                            };
                            break;
                        }
                        cur = cur.parentElement;
                    }
                    let coveringElement = null;
                    if (rect.width > 0 && rect.height > 0 && cs.display !== 'none' && cs.visibility !== 'hidden') {
                        const cx = rect.left + rect.width / 2;
                        const cy = rect.top + rect.height / 2;
                        if (cx >= 0 && cy >= 0 && cx <= window.innerWidth && cy <= window.innerHeight) {
                            const topEl = document.elementFromPoint(cx, cy);
                            if (topEl && topEl !== el && !el.contains(topEl) && !topEl.contains(el)) {
                                coveringElement = {
                                    tag: topEl.tagName.toLowerCase(),
                                    id: topEl.id || null,
                                    class: typeof topEl.className === 'string' ? topEl.className.slice(0, 80) : null
                                };
                            }
                        }
                    }
                    return {
                        connected: el.isConnected,
                        display: cs.display,
                        visibility: cs.visibility,
                        opacity: cs.opacity,
                        rect: { x: Math.round(rect.x), y: Math.round(rect.y), w: Math.round(rect.width), h: Math.round(rect.height) },
                        hidden_ancestor: hiddenAncestor,
                        covering_element: coveringElement
                    };
                }"""
            )
            diag["selector"] = desc
            return diag
        except Exception as exc:
            return {"selector": desc, "connected": False, "inspection_error": str(exc)}

    @classmethod
    def prepare_actionable_locator(
        cls,
        page: Page,
        step: dict[str, Any],
        ctx: dict[str, Any],
        *,
        require_enabled: bool = False,
        require_visible: bool = True,
    ) -> Locator:
        elem_timeout = int(
            step.get("timeout_ms")
            or ctx.get("element_timeout_ms")
            or ctx.get("timeout_ms")
            or settings.ELEMENT_TIMEOUT_MS
        )
        locator, desc = cls.resolve_locator(page, step, ctx)
        cls.check_viewport_hidden_mobile(page, locator, desc)

        try:
            locator.wait_for(state="attached", timeout=elem_timeout)
        except PlaywrightTimeoutError as exc:
            ctx["element_diagnostics"] = {"selector": desc, "state": "missing", "timeout_ms": elem_timeout}
            raise BlockedTestError(
                f"Element '{desc}' does not exist in DOM on '{page.url}' within {elem_timeout}ms."
            ) from exc
        except PlaywrightError as exc:
            if "detached" in str(exc).lower():
                # Re-resolve once for React/SPA re-render
                locator, desc = cls.resolve_locator(page, step, ctx)
                try:
                    locator.wait_for(state="attached", timeout=elem_timeout)
                except Exception as exc2:
                    ctx["element_diagnostics"] = {"selector": desc, "state": "detached", "error": str(exc2)}
                    raise BlockedTestError(
                        f"Element '{desc}' detached from DOM during re-render on '{page.url}'."
                    ) from exc2
            else:
                raise

        cls.check_viewport_hidden_mobile(page, locator, desc)

        if require_visible:
            try:
                locator.wait_for(state="visible", timeout=elem_timeout)
            except PlaywrightTimeoutError as exc:
                diag = cls.inspect_element_diagnostics(locator, desc)
                diag["state"] = "detached" if diag.get("connected") is False else "hidden"
                ctx["element_diagnostics"] = diag
                if diag["state"] == "detached":
                    raise BlockedTestError(
                        f"Element '{desc}' became detached from DOM on '{page.url}'."
                    ) from exc
                anc = diag.get("hidden_ancestor")
                anc_detail = ""
                if anc:
                    anc_id = f"#{anc['id']}" if anc.get("id") else ""
                    x_show = f", x-show={anc['x_show']}" if anc.get("x_show") else ""
                    anc_detail = (
                        f" (hidden by ancestor '{anc['tag']}{anc_id}': "
                        f"display={anc['display']}, visibility={anc['visibility']}{x_show})"
                    )
                raise BlockedTestError(
                    f"Element '{desc}' exists in DOM but is not visible on '{page.url}' within {elem_timeout}ms{anc_detail}."
                ) from exc

        if require_enabled:
            if not locator.is_enabled():
                diag = cls.inspect_element_diagnostics(locator, desc)
                diag["state"] = "disabled"
                ctx["element_diagnostics"] = diag
                raise BlockedTestError(f"Element '{desc}' is visible but disabled.")

            diag = cls.inspect_element_diagnostics(locator, desc)
            cov = diag.get("covering_element")
            if cov:
                diag["state"] = "covered"
                ctx["element_diagnostics"] = diag
                cov_id = f"#{cov['id']}" if cov.get("id") else ""
                raise BlockedTestError(
                    f"Element '{desc}' is visible but covered by '{cov['tag']}{cov_id}'."
                )

        return locator


class ActionExecutor:
    """Executes controlled Playwright UI actions with bounded timeouts."""

    @staticmethod
    def resolve_step_value(raw_value: str | None, secret_map: dict[str, str]) -> str:
        if raw_value is None:
            return ""
        resolved = raw_value
        for placeholder, secret_val in secret_map.items():
            resolved = resolved.replace(placeholder, secret_val)
        return resolved

    @staticmethod
    def _timeout(step: dict[str, Any], ctx: dict[str, Any], key: str, default: int) -> int:
        return int(step.get("timeout_ms") or ctx.get(key) or ctx.get("timeout_ms") or default)

    @classmethod
    def navigate(cls, page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        target = urljoin(ctx["base_url"].rstrip("/") + "/", (step.get("url") or "/").lstrip("/"))
        NavigationService.navigate(
            page,
            target,
            ctx,
            wait_until=str(step.get("wait_until") or "domcontentloaded"),
            ready_selector=step.get("ready_selector"),
            ready_check=step.get("ready_check"),
            retry_log=ctx.get("retry_log"),
        )

    @classmethod
    def click(cls, page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        timeout = cls._timeout(step, ctx, "action_timeout_ms", settings.ACTION_TIMEOUT_MS)
        locator = LocatorService.prepare_actionable_locator(page, step, ctx, require_enabled=True)
        locator.click(timeout=timeout)

    @classmethod
    def double_click(cls, page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        timeout = cls._timeout(step, ctx, "action_timeout_ms", settings.ACTION_TIMEOUT_MS)
        locator = LocatorService.prepare_actionable_locator(page, step, ctx, require_enabled=True)
        locator.dblclick(timeout=timeout)

    @classmethod
    def fill(cls, page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        timeout = cls._timeout(step, ctx, "action_timeout_ms", settings.ACTION_TIMEOUT_MS)
        val = cls.resolve_step_value(step.get("value"), ctx["secret_map"])
        locator = LocatorService.prepare_actionable_locator(page, step, ctx, require_enabled=True)
        locator.fill(val, timeout=timeout)

    @classmethod
    def type_text(cls, page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        timeout = cls._timeout(step, ctx, "action_timeout_ms", settings.ACTION_TIMEOUT_MS)
        val = cls.resolve_step_value(step.get("value"), ctx["secret_map"])
        locator = LocatorService.prepare_actionable_locator(page, step, ctx, require_enabled=True)
        locator.type(val, timeout=timeout)

    @classmethod
    def clear(cls, page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        timeout = cls._timeout(step, ctx, "action_timeout_ms", settings.ACTION_TIMEOUT_MS)
        locator = LocatorService.prepare_actionable_locator(page, step, ctx, require_enabled=True)
        locator.clear(timeout=timeout)

    @classmethod
    def select(cls, page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        timeout = cls._timeout(step, ctx, "action_timeout_ms", settings.ACTION_TIMEOUT_MS)
        locator = LocatorService.prepare_actionable_locator(page, step, ctx, require_enabled=True)
        locator.select_option(step.get("value") or "", timeout=timeout)

    @classmethod
    def check(cls, page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        timeout = cls._timeout(step, ctx, "action_timeout_ms", settings.ACTION_TIMEOUT_MS)
        locator = LocatorService.prepare_actionable_locator(page, step, ctx, require_enabled=True)
        locator.check(timeout=timeout)

    @classmethod
    def uncheck(cls, page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        timeout = cls._timeout(step, ctx, "action_timeout_ms", settings.ACTION_TIMEOUT_MS)
        locator = LocatorService.prepare_actionable_locator(page, step, ctx, require_enabled=True)
        locator.uncheck(timeout=timeout)

    @classmethod
    def hover(cls, page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        timeout = cls._timeout(step, ctx, "action_timeout_ms", settings.ACTION_TIMEOUT_MS)
        locator = LocatorService.prepare_actionable_locator(page, step, ctx, require_enabled=False)
        locator.hover(timeout=timeout)

    @classmethod
    def focus(cls, page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        timeout = cls._timeout(step, ctx, "action_timeout_ms", settings.ACTION_TIMEOUT_MS)
        locator = LocatorService.prepare_actionable_locator(page, step, ctx, require_enabled=False)
        locator.focus(timeout=timeout)

    @classmethod
    def press(cls, page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        timeout = cls._timeout(step, ctx, "action_timeout_ms", settings.ACTION_TIMEOUT_MS)
        locator = LocatorService.prepare_actionable_locator(page, step, ctx, require_enabled=True)
        locator.press(step.get("value") or "Enter", timeout=timeout)

    @classmethod
    def scroll(cls, page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        if step.get("selector") or step.get("role") or step.get("test_id"):
            timeout = cls._timeout(step, ctx, "action_timeout_ms", settings.ACTION_TIMEOUT_MS)
            locator = LocatorService.prepare_actionable_locator(
                page, step, ctx, require_enabled=False, require_visible=False
            )
            locator.scroll_into_view_if_needed(timeout=timeout)
        else:
            scroll_y = int(step.get("scroll_y") or 600)
            page.evaluate("(y) => window.scrollBy(0, y)", scroll_y)

    @staticmethod
    def wait_for_selector(page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        LocatorService.prepare_actionable_locator(page, step, ctx, require_enabled=False)

    @classmethod
    def wait_for_url(cls, page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        timeout = cls._timeout(step, ctx, "navigation_timeout_ms", settings.NAVIGATION_TIMEOUT_MS)
        pattern = step.get("expected_pattern") or step.get("url") or ""
        page.wait_for_url(f"**{pattern}**" if pattern and "*" not in pattern else pattern, timeout=timeout)

    @classmethod
    def wait_for_text(cls, page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        timeout = cls._timeout(step, ctx, "element_timeout_ms", settings.ELEMENT_TIMEOUT_MS)
        expected = step.get("expected_text") or step.get("value") or ""
        page.get_by_text(expected).first.wait_for(state="visible", timeout=timeout)

    @classmethod
    def upload_file(cls, page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        timeout = cls._timeout(step, ctx, "action_timeout_ms", settings.ACTION_TIMEOUT_MS)
        file_path = step.get("file_path") or step.get("value") or ""
        if not file_path:
            raise BlockedTestError("upload_file requires a valid 'file_path'.")
        locator = LocatorService.prepare_actionable_locator(
            page, step, ctx, require_enabled=True, require_visible=False
        )
        locator.set_input_files(str(file_path), timeout=timeout)

    @classmethod
    def download_file(cls, page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        timeout = cls._timeout(step, ctx, "navigation_timeout_ms", settings.NAVIGATION_TIMEOUT_MS)
        locator = LocatorService.prepare_actionable_locator(page, step, ctx, require_enabled=True)
        with page.expect_download(timeout=timeout) as dl_info:
            locator.click(timeout=timeout)
        download = dl_info.value
        downloads_log = ctx.get("downloads_log")
        if isinstance(downloads_log, list):
            downloads_log.append(
                {
                    "suggested_filename": download.suggested_filename,
                    "url": download.url,
                }
            )

    @staticmethod
    def handle_dialog(page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        """Register a one-shot dialog listener before the triggering step runs."""
        dialog_action = str(step.get("dialog_action") or "accept").lower()
        prompt_text = step.get("prompt_text")

        def _on_dialog(dialog) -> None:
            dialogs_log = ctx.get("dialogs_log")
            if isinstance(dialogs_log, list):
                dialogs_log.append({"type": dialog.type, "message": dialog.message})
            if dialog_action == "dismiss":
                dialog.dismiss()
            elif prompt_text is not None:
                dialog.accept(str(prompt_text))
            else:
                dialog.accept()

        page.once("dialog", _on_dialog)

    @classmethod
    def handle_popup(cls, page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        timeout = cls._timeout(step, ctx, "navigation_timeout_ms", settings.NAVIGATION_TIMEOUT_MS)
        locator = LocatorService.prepare_actionable_locator(page, step, ctx, require_enabled=True)
        with page.expect_popup(timeout=timeout) as popup_info:
            locator.click(timeout=timeout)
        popup = popup_info.value
        popup.wait_for_load_state("domcontentloaded", timeout=timeout)
        popups_log = ctx.get("popups_log")
        if isinstance(popups_log, list):
            popups_log.append({"url": popup.url, "title": popup.title()})
        popup.close()

    @staticmethod
    def switch_frame(page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        frame_sel = step.get("frame_selector") or step.get("selector")
        if not frame_sel or str(frame_sel).lower() in {"main", "default", "top"}:
            ctx["active_frame"] = None
            return
        frame_el = page.locator(str(frame_sel)).first
        frame_el.wait_for(state="attached", timeout=settings.ELEMENT_TIMEOUT_MS)
        handle = frame_el.element_handle()
        frame = handle.content_frame() if handle else None
        if frame is None:
            raise BlockedTestError(f"Could not switch into iframe '{frame_sel}'.")
        ctx["active_frame"] = frame

    @staticmethod
    def screenshot(page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        step_shots = ctx.get("step_screenshots")
        if isinstance(step_shots, list):
            label = str(step.get("value") or f"custom_{len(step_shots) + 1}")
            step_shots.append((label, page.screenshot(full_page=False)))

    @staticmethod
    def check_responsive(page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        w = int(step.get("viewport_width") or 375)
        h = int(step.get("viewport_height") or 667)
        page.set_viewport_size({"width": w, "height": h})
        overflow = page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth")
        if overflow:
            raise AssertionError(f"Horizontal overflow detected at viewport {w}x{h}.")


class AssertionEngine:
    """Executes deterministic Playwright UI assertions with bounded assertion timeouts."""

    @staticmethod
    def assert_visible(page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        locator = LocatorService.prepare_actionable_locator(page, step, ctx, require_enabled=False)
        if not locator.is_visible():
            target = step.get("selector") or step.get("role") or step.get("text")
            raise AssertionError(f"Element '{target}' is not visible.")

    @staticmethod
    def assert_hidden(page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        timeout = int(
            step.get("timeout_ms") or ctx.get("assertion_timeout_ms") or settings.ASSERTION_TIMEOUT_MS
        )
        loc, desc = LocatorService.resolve_locator(page, step, ctx)
        try:
            loc.wait_for(state="hidden", timeout=timeout)
        except PlaywrightTimeoutError as exc:
            raise AssertionError(f"Expected '{desc}' to be hidden, but it remained visible.") from exc

    @staticmethod
    def assert_text(page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        assert_timeout = int(
            step.get("timeout_ms") or ctx.get("assertion_timeout_ms") or ctx.get("timeout_ms") or settings.ASSERTION_TIMEOUT_MS
        )
        expected = step.get("expected_text") or step.get("value") or ""
        locator = LocatorService.prepare_actionable_locator(page, step, ctx, require_enabled=False)
        actual = locator.inner_text(timeout=assert_timeout)
        if expected not in actual:
            raise AssertionError(f"Expected text '{expected}' not found in '{actual}'.")

    @staticmethod
    def assert_url(page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        expected = step.get("expected_pattern") or step.get("url") or ""
        nav_timeout = int(ctx.get("navigation_timeout_ms") or settings.NAVIGATION_TIMEOUT_MS)
        page.wait_for_load_state("domcontentloaded", timeout=nav_timeout)
        if expected not in page.url:
            raise AssertionError(f"Expected URL pattern '{expected}', got '{page.url}'.")

    @staticmethod
    def assert_title(page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        expected = step.get("expected_text") or step.get("value") or ""
        actual = page.title()
        if expected not in actual:
            raise AssertionError(f"Expected title '{expected}', got '{actual}'.")

    @staticmethod
    def assert_enabled(page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        locator = LocatorService.prepare_actionable_locator(page, step, ctx, require_enabled=False)
        if not locator.is_enabled():
            raise AssertionError(f"Expected element '{step.get('selector') or step.get('role')}' to be enabled.")

    @staticmethod
    def assert_disabled(page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        locator = LocatorService.prepare_actionable_locator(page, step, ctx, require_enabled=False)
        if not locator.is_disabled():
            raise AssertionError(f"Expected element '{step.get('selector') or step.get('role')}' to be disabled.")

    @staticmethod
    def assert_checked(page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        locator = LocatorService.prepare_actionable_locator(page, step, ctx, require_enabled=False)
        if not locator.is_checked():
            raise AssertionError(f"Expected checkbox/radio '{step.get('selector') or step.get('label')}' to be checked.")

    @staticmethod
    def assert_attribute(page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        attr = str(step.get("attribute") or "")
        expected = str(step.get("value") or step.get("expected_text") or "")
        locator = LocatorService.prepare_actionable_locator(page, step, ctx, require_enabled=False)
        actual = locator.get_attribute(attr)
        if actual != expected:
            raise AssertionError(f"Expected attribute '{attr}' == '{expected}', got '{actual}'.")

    @staticmethod
    def assert_element_count(page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        expected = int(step.get("expected_count") if step.get("expected_count") is not None else 1)
        active_frame: Frame | None = ctx.get("active_frame")
        root: Page | Frame = active_frame if active_frame is not None else page
        loc, desc = LocatorService.build_locator_from_spec(root, step)
        if loc is None:
            raise BlockedTestError("assert_element_count requires a valid selector or locator.")
        actual = loc.count()
        if actual != expected:
            raise AssertionError(f"Expected {expected} element(s) for '{desc}', found {actual}.")

    @staticmethod
    def assert_http_response(page: Page, step: dict[str, Any], ctx: dict[str, Any]) -> None:
        expected_status = int(step.get("expected_status") or 200)
        url_pattern = str(step.get("expected_pattern") or step.get("url") or "")
        responses: list[dict[str, Any]] = ctx.get("responses_log") or []
        matching = [r for r in responses if (not url_pattern or url_pattern in str(r.get("url", "")))]
        if not matching:
            raise AssertionError(f"No HTTP response recorded matching '{url_pattern}'.")
        if not any(int(r.get("status", 0)) == expected_status for r in matching):
            statuses = [r.get("status") for r in matching]
            raise AssertionError(f"Expected HTTP {expected_status} for '{url_pattern}', got {statuses}.")

    @staticmethod
    def verify_post_run_checks(
        checks: dict[str, Any],
        console_errors: list[Any],
        network_errors: list[dict[str, Any]],
    ) -> None:
        blocking_console = [
            e
            for e in console_errors
            if isinstance(e, str) or (isinstance(e, dict) and e.get("relevance") == "blocking_app_error")
        ]
        if checks.get("fail_on_console_error", True) and blocking_console:
            raise AssertionError(f"Console errors detected: {blocking_console}")

        relevant_5xx = [
            e
            for e in network_errors
            if e.get("status", 0) >= 500
            and e.get("relevance", "relevant_http_error") == "relevant_http_error"
        ]
        if checks.get("fail_on_network_5xx", True) and relevant_5xx:
            raise AssertionError(f"Server 5xx network errors detected: {relevant_5xx}")


class ExecutionRecoveryService:
    """Handles bounded transient step retries and safe browser crash recovery between tests."""

    @staticmethod
    def run_step_with_recovery(
        page: Page,
        idx: int,
        step: dict[str, Any],
        handler: Callable[[Page, dict[str, Any], dict[str, Any]], None],
        exec_ctx: dict[str, Any],
        retry_log: list[dict[str, Any]],
        max_retries: int,
    ) -> None:
        action = str(step.get("action") or "")
        selector = (
            step.get("selector")
            or step.get("role")
            or step.get("label")
            or step.get("text")
            or step.get("url")
        )
        attempt = 0
        while True:
            try:
                handler(page, step, exec_ctx)
                if attempt > 0:
                    retry_log.append(
                        {
                            "step": idx,
                            "action": action,
                            "selector": selector,
                            "retry_attempt": attempt,
                            "retry_outcome": "succeeded",
                            "final_status": "passed",
                        }
                    )
                return
            except Exception as exc:
                classified = ErrorClassifier.classify(exc)
                is_viewport_mismatch = "viewport mismatch" in str(exc).lower()
                can_retry = (
                    attempt < max_retries
                    and action != "navigate"
                    and not is_viewport_mismatch
                    and classified.is_transient
                    and not classified.is_infrastructure
                )
                if can_retry:
                    attempt += 1
                    retry_log.append(
                        {
                            "step": idx,
                            "action": action,
                            "selector": selector,
                            "original_failure": str(exc),
                            "retry_attempt": attempt,
                            "retry_outcome": "retrying",
                            "final_status": "retrying",
                        }
                    )
                    page.wait_for_timeout(400)
                    continue
                if attempt > 0:
                    retry_log.append(
                        {
                            "step": idx,
                            "action": action,
                            "selector": selector,
                            "original_failure": str(exc),
                            "retry_attempt": attempt,
                            "retry_outcome": "failed",
                            "final_status": classified.category.lower(),
                        }
                    )
                raise

    @staticmethod
    def recover_browser_if_needed(browser_manager: BrowserManager) -> bool:
        """Restart the browser if disconnected/crashed so remaining isolated tests can proceed."""
        if browser_manager.is_healthy():
            return False
        logger.warning("Browser unhealthy after test execution; restarting browser instance.")
        browser_manager.restart()
        return True
