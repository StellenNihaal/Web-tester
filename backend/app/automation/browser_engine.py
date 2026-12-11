import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from playwright.sync_api import Browser, BrowserContext, Page, Playwright, sync_playwright

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BrowserConfig:
    """Configurable Playwright browser, viewport, locale, TLS, and artifact options."""

    browser_type: str = "chromium"
    headless: bool = True
    viewport_width: int = 1920
    viewport_height: int = 1080
    device_scale_factor: float = 1.0
    is_mobile: bool = False
    locale: Optional[str] = None
    timezone_id: Optional[str] = None
    user_agent: Optional[str] = None
    ignore_https_errors: bool = False
    record_screenshots: bool = True
    record_video: bool = True
    record_trace: bool = True
    trace_snapshots: bool = False
    launch_timeout_ms: int = 30000
    navigation_timeout_ms: int = 45000
    element_timeout_ms: int = 15000
    action_timeout_ms: int = 15000
    assertion_timeout_ms: int = 15000

    @classmethod
    def mobile_preset(cls, **overrides: Any) -> "BrowserConfig":
        """Return a standard mobile viewport preset with optional overrides."""
        params: dict[str, Any] = {
            "viewport_width": 390,
            "viewport_height": 844,
            "device_scale_factor": 2.0,
            "is_mobile": True,
        }
        params.update(overrides)
        return cls(**params)


class BrowserManager:
    """Manages synchronous Playwright lifecycle, browser launch, health checks, and crash recovery."""

    SUPPORTED_BROWSERS = {"chromium", "firefox", "webkit"}

    def __init__(
        self,
        browser_type: str = "chromium",
        headless: bool = True,
        default_timeout_ms: int = 15000,
        launch_timeout_ms: int = 30000,
        navigation_timeout_ms: int = 45000,
    ) -> None:
        normalized = browser_type.lower().strip()
        if normalized not in self.SUPPORTED_BROWSERS:
            raise ValueError(
                f"Unsupported browser '{browser_type}'. Supported: {sorted(self.SUPPORTED_BROWSERS)}"
            )
        if launch_timeout_ms <= 0 or default_timeout_ms <= 0 or navigation_timeout_ms <= 0:
            raise ValueError("Browser timeouts must be positive finite values (unlimited timeouts are disallowed).")

        self.browser_type = normalized
        self.headless = headless
        self.default_timeout_ms = default_timeout_ms
        self.launch_timeout_ms = launch_timeout_ms
        self.navigation_timeout_ms = navigation_timeout_ms

        self._playwright: Optional[Playwright] = None
        self._browser: Optional[Browser] = None
        self._contexts: list[BrowserContext] = []

    @property
    def browser(self) -> Optional[Browser]:
        return self._browser

    def start(self) -> "BrowserManager":
        """Launch synchronous Playwright and the configured browser with bounded launch timeout."""
        if self.is_healthy():
            return self
        self._close_browser_only()
        if self._playwright is None:
            self._playwright = sync_playwright().start()
        launcher = getattr(self._playwright, self.browser_type)
        self._browser = launcher.launch(
            headless=self.headless,
            timeout=self.launch_timeout_ms,
        )
        logger.info(
            "Launched Playwright %s (headless=%s, launch_timeout_ms=%s)",
            self.browser_type,
            self.headless,
            self.launch_timeout_ms,
        )
        return self

    def is_healthy(self) -> bool:
        """Verify that the browser process is alive and connected."""
        if self._browser is None:
            return False
        try:
            return bool(self._browser.is_connected())
        except Exception:
            return False

    def ensure_healthy(self) -> "BrowserManager":
        """Ensure the browser is connected; restart safely if crashed or disconnected."""
        if not self.is_healthy():
            logger.warning("Playwright browser %s is disconnected or unlaunched; restarting.", self.browser_type)
            return self.restart()
        return self

    def restart(self) -> "BrowserManager":
        """Close any crashed/stale browser instance and launch a fresh one."""
        self._close_browser_only()
        return self.start()

    def new_context(
        self,
        viewport_width: int = 1280,
        viewport_height: int = 720,
        timeout_ms: Optional[int] = None,
        config: Optional[BrowserConfig] = None,
        video_dir: Optional[Path] = None,
        storage_state: Optional[str] = None,
    ) -> BrowserContext:
        """Create an isolated browser context with configured viewport, locale, TLS, and timeouts."""
        self.ensure_healthy()
        assert self._browser is not None

        eff_w = config.viewport_width if config else viewport_width
        eff_h = config.viewport_height if config else viewport_height
        context_kwargs: dict[str, Any] = {
            "viewport": {"width": eff_w, "height": eff_h},
            "ignore_https_errors": config.ignore_https_errors if config else False,
        }
        if config is not None:
            if config.device_scale_factor and config.device_scale_factor != 1.0:
                context_kwargs["device_scale_factor"] = config.device_scale_factor
            if config.is_mobile and self.browser_type != "firefox":
                context_kwargs["is_mobile"] = True
            if config.locale:
                context_kwargs["locale"] = config.locale
            if config.timezone_id:
                context_kwargs["timezone_id"] = config.timezone_id
            if config.user_agent:
                context_kwargs["user_agent"] = config.user_agent
        if video_dir is not None and (config is None or config.record_video):
            context_kwargs["record_video_dir"] = str(video_dir)
            context_kwargs["record_video_size"] = {"width": eff_w, "height": eff_h}
        if storage_state:
            context_kwargs["storage_state"] = storage_state

        context = self._browser.new_context(**context_kwargs)
        effective_timeout = timeout_ms or (config.element_timeout_ms if config else self.default_timeout_ms)
        effective_nav_timeout = config.navigation_timeout_ms if config else self.navigation_timeout_ms
        context.set_default_timeout(effective_timeout)
        context.set_default_navigation_timeout(effective_nav_timeout)
        self._contexts.append(context)
        return context

    def new_page(self, context: BrowserContext) -> Page:
        """Open a fresh page inside an isolated browser context."""
        return context.new_page()

    def close_context(self, context: BrowserContext) -> None:
        """Close a specific browser context safely, ensuring videos finalize."""
        try:
            context.close()
        except Exception:
            logger.warning("Failed to close browser context cleanly", exc_info=True)
        finally:
            if context in self._contexts:
                self._contexts.remove(context)

    def _close_browser_only(self) -> None:
        for ctx in list(self._contexts):
            try:
                ctx.close()
            except Exception:
                logger.warning("Failed to close browser context cleanly", exc_info=True)
        self._contexts.clear()

        if self._browser is not None:
            try:
                self._browser.close()
            except Exception:
                logger.warning("Failed to close browser cleanly", exc_info=True)
            self._browser = None

    def close(self) -> None:
        """Close all contexts, the browser, and the Playwright driver cleanly."""
        self._close_browser_only()
        if self._playwright is not None:
            try:
                self._playwright.stop()
            except Exception:
                logger.warning("Failed to stop Playwright cleanly", exc_info=True)
            self._playwright = None

    @property
    def active_context_count(self) -> int:
        return len(self._contexts)

    def __enter__(self) -> "BrowserManager":
        return self.start()

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()


class BrowserContextManager:
    """Manages isolated per-test BrowserContext creation, trace startup, and finalization."""

    def __init__(self, browser_manager: BrowserManager) -> None:
        self.browser_manager = browser_manager

    def open_isolated_context(
        self,
        config: BrowserConfig,
        *,
        video_dir: Optional[Path] = None,
        storage_state: Optional[str] = None,
    ) -> BrowserContext:
        ctx = self.browser_manager.new_context(
            config=config,
            video_dir=video_dir,
            storage_state=storage_state,
        )
        if config.record_trace:
            ctx.tracing.start(
                screenshots=True,
                snapshots=config.trace_snapshots,
                sources=False,
            )
        return ctx

    def finalize_and_close(
        self,
        context: Optional[BrowserContext],
        *,
        trace_path: Optional[Path] = None,
    ) -> Optional[Path]:
        """Stop tracing, close context (finalizing video), and return trace_path if saved."""
        saved_trace: Optional[Path] = None
        if context is None:
            return None
        try:
            if trace_path is not None:
                try:
                    context.tracing.stop(path=str(trace_path))
                    if trace_path.exists():
                        saved_trace = trace_path
                except Exception:
                    logger.warning("Failed to stop Playwright tracing cleanly", exc_info=True)
        finally:
            self.browser_manager.close_context(context)
        return saved_trace


class PageManager:
    """Manages single-test Page lifecycle and telemetry listeners (never shared across tests)."""

    @staticmethod
    def create_page(
        context: BrowserContext,
        *,
        console_errors: list[Any],
        network_errors: list[dict[str, Any]],
        on_crash: Optional[Callable[[], None]] = None,
        telemetry: Any = None,
    ) -> Page:
        page = context.new_page()

        def _on_console(msg) -> None:
            if msg.type != "error":
                return
            if telemetry is not None:
                loc_url = ""
                line_num: int | None = None
                col_num: int | None = None
                try:
                    loc_dict = msg.location or {}
                    loc_url = loc_dict.get("url") or ""
                    if isinstance(loc_dict.get("lineNumber"), int) and loc_dict["lineNumber"] >= 0:
                        line_num = loc_dict["lineNumber"] + 1
                    if isinstance(loc_dict.get("columnNumber"), int) and loc_dict["columnNumber"] >= 0:
                        col_num = loc_dict["columnNumber"] + 1
                except Exception:
                    loc_url = ""
                telemetry.record_console(
                    msg.text,
                    page_url=page.url,
                    location_url=loc_url,
                    line_number=line_num,
                    column_number=col_num,
                    is_pageerror=False,
                )
            else:
                console_errors.append(msg.text)

        def _on_pageerror(err) -> None:
            if telemetry is not None:
                msg_text = getattr(err, "message", None) or str(err)
                stack_text = getattr(err, "stack", None)
                if not stack_text and "\n" in str(err):
                    stack_text = str(err)
                telemetry.record_console(
                    msg_text,
                    page_url=page.url,
                    stack=stack_text,
                    is_pageerror=True,
                )
            else:
                console_errors.append(str(err))

        def _on_response(resp) -> None:
            if resp.status < 400:
                return
            if telemetry is not None:
                rtype = ""
                req_id: str | None = None
                try:
                    rtype = resp.request.resource_type or ""
                    req_id = (
                        telemetry.get_request_id(resp.request)
                        if hasattr(telemetry, "get_request_id")
                        else str(id(resp.request))
                    )
                except Exception:
                    rtype = ""
                telemetry.record_network(
                    resp.url,
                    status=resp.status,
                    resource_type=rtype,
                    request_id=req_id,
                )
            else:
                network_errors.append({"url": resp.url, "status": resp.status})

        def _on_requestfailed(req) -> None:
            if telemetry is not None:
                req_id = (
                    telemetry.get_request_id(req)
                    if hasattr(telemetry, "get_request_id")
                    else str(id(req))
                )
                telemetry.record_network(
                    req.url,
                    failure=req.failure or "request_failed",
                    resource_type=req.resource_type or "",
                    request_id=req_id,
                )
            else:
                network_errors.append({"url": req.url, "failure": req.failure or "request_failed"})

        page.on("console", _on_console)
        page.on("pageerror", _on_pageerror)
        page.on("response", _on_response)
        page.on("requestfailed", _on_requestfailed)
        if on_crash is not None:
            page.on("crash", lambda _: on_crash())
        return page

    @staticmethod
    def close_page(page: Optional[Page]) -> None:
        if page is None:
            return
        try:
            if not page.is_closed():
                page.close()
        except Exception:
            logger.debug("Page close ignored for already-closed/crashed page", exc_info=True)


# Backward-compatible alias
BrowserEngine = BrowserManager
