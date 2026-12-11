import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlparse

from sqlalchemy.orm import Session

from app.automation.browser_engine import BrowserConfig, BrowserManager, PageManager
from app.automation.playwright_services import ErrorClassifier, ExecutionRecoveryService
from app.config import settings
from app.database.base import utc_now
from app.models.auth_profile import AuthProfile
from app.models.discovery import DiscoveredPage
from app.models.project import Project
from app.security.credential_vault import decrypt_credentials
from app.security.execution_policy import DomainRateLimiter
from app.security.target_validation import TargetValidationError, is_domain_allowed, validate_target_url
from app.services.website_analyzer import AnalyzedPage, analyze_page, normalize_link

logger = logging.getLogger(__name__)


@dataclass
class CrawlConfig:
    """Configurable limits, safety, and browser settings for controlled route discovery."""

    max_depth: int = 2
    max_pages: int = 20
    max_duration_s: int = 180
    max_redirects: int = 5
    max_concurrent_pages: int = 1
    max_pagination_per_path: int = 3
    requests_per_second: float = 5.0
    timeout_ms: int = 20000
    max_scrolls: int = 1
    browser: str = "chromium"
    viewport_width: int = 1280
    viewport_height: int = 720
    allow_local: bool = False
    capture_screenshots: bool = False
    auth_profile_id: int | None = None
    custom_headers: dict[str, str] | None = None


@dataclass
class _CrawlEntry:
    original_url: str
    final_url: str
    route_path: str
    title: str | None
    requires_auth: bool
    http_status: int | None
    discovery_status: str  # discovered | partial | auth_required | failed
    crawl_depth: int
    parent_page: str | None
    interactive_elements: dict[str, Any]
    navigation_links: list[str]


class RouteDiscoveryService:
    """Fault-tolerant crawler for authorized websites, persisting structured DOM metadata to MySQL."""

    def __init__(self, db: Session) -> None:
        self.db = db

    @staticmethod
    def _inspect_redirect_chain(
        response: Any,
        *,
        allowed_domains: list[str],
        allow_local: bool,
        max_redirects: int,
    ) -> int:
        if response is None:
            return 0
        hops: list[str] = []
        req = getattr(response, "request", None)
        while req is not None:
            url = getattr(req, "url", None)
            if url:
                hops.append(str(url))
            req = getattr(req, "redirected_from", None)
            if len(hops) > 25:
                break
        hops.reverse()
        redirect_count = max(0, len(hops) - 1)
        if redirect_count > max_redirects:
            raise TargetValidationError(
                f"Redirect loop detected ({redirect_count} redirects > max {max_redirects})."
            )
        seen_hops: set[str] = set()
        for hop_url in hops:
            validate_target_url(
                hop_url,
                allowed_domains=allowed_domains,
                allow_local=allow_local,
            )
            norm_hop = normalize_link(hop_url, hop_url) or hop_url
            if norm_hop in seen_hops and redirect_count > 0:
                raise TargetValidationError(f"Redirect cycle detected at '{norm_hop}'.")
            seen_hops.add(norm_hop)
        return redirect_count

    @staticmethod
    def _wait_for_spa_readiness(page: Any, timeout_ms: int = 1500) -> None:
        """Briefly wait for SPA client hydration if initial DOM has no visible text or controls."""
        try:
            has_content = page.evaluate(
                "() => ((document.body && document.body.innerText || '').trim().length > 0) "
                "|| document.querySelectorAll('a[href], button, form, input').length > 0"
            )
            if has_content:
                return
            page.wait_for_function(
                "() => ((document.body && document.body.innerText || '').trim().length > 0) "
                "|| document.querySelectorAll('a[href], button, form, input').length > 0",
                timeout=min(timeout_ms, 1500),
            )
        except Exception:
            pass

    @staticmethod
    def _pagination_key(url: str) -> str | None:
        parsed = urlparse(url)
        pairs = parse_qsl(parsed.query, keep_blank_values=False)
        for k, _ in pairs:
            if k.lower() in {"page", "p", "pg", "offset"}:
                return f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
        return None

    @staticmethod
    def _classify_network_errors(
        raw_errors: list[dict[str, Any]],
        allowed_domains: list[str],
    ) -> dict[str, list[dict[str, Any]]]:
        first_party: list[dict[str, Any]] = []
        third_party: list[dict[str, Any]] = []
        for err in raw_errors:
            host = (urlparse(str(err.get("url") or "")).hostname or "").lower()
            if host and is_domain_allowed(host, allowed_domains):
                first_party.append(err)
            else:
                third_party.append(err)
        return {"target_errors": first_party, "third_party_errors": third_party}

    def _build_auth_context_options(
        self, project_id: int, cfg: CrawlConfig
    ) -> tuple[str | None, dict[str, str]]:
        storage_state_path: str | None = None
        headers: dict[str, str] = dict(cfg.custom_headers or {})
        if cfg.auth_profile_id is None:
            return storage_state_path, headers

        profile = (
            self.db.query(AuthProfile)
            .filter(AuthProfile.id == cfg.auth_profile_id, AuthProfile.project_id == project_id)
            .first()
        )
        if profile is None:
            return storage_state_path, headers

        if profile.storage_state_path and Path(profile.storage_state_path).exists():
            storage_state_path = profile.storage_state_path

        try:
            creds = decrypt_credentials(profile.encrypted_credentials)
        except Exception:
            creds = {}

        if creds.get("bearer_token"):
            headers["Authorization"] = f"Bearer {creds['bearer_token']}"
        elif creds.get("api_key"):
            header_name = str(creds.get("api_key_header") or "X-API-Key")
            headers[header_name] = str(creds["api_key"])
        if isinstance(creds.get("headers"), dict):
            for k, v in creds["headers"].items():
                headers[str(k)] = str(v)

        return storage_state_path, headers

    def _crawl_single_page(
        self,
        *,
        engine: BrowserManager,
        context: Any,
        browser_cfg: BrowserConfig,
        storage_state_path: str | None,
        extra_headers: dict[str, str],
        project: Project,
        cfg: CrawlConfig,
        norm_current: str,
        depth: int,
        parent_url: str | None,
        screenshot_dir: Path,
        shot_index: int,
    ) -> tuple[_CrawlEntry, list[str], Any]:
        ExecutionRecoveryService.recover_browser_if_needed(engine)
        if context not in engine._contexts:
            context = engine.new_context(config=browser_cfg, storage_state=storage_state_path)
            if extra_headers:
                context.set_extra_http_headers(extra_headers)

        page_console_errors: list[str] = []
        page_network_errors: list[dict[str, Any]] = []
        crashed = False

        def _mark_crash() -> None:
            nonlocal crashed
            crashed = True

        page = PageManager.create_page(
            context,
            console_errors=page_console_errors,
            network_errors=page_network_errors,
            on_crash=_mark_crash,
        )

        try:
            response = page.goto(
                norm_current,
                wait_until="domcontentloaded",
                timeout=cfg.timeout_ms,
            )
            http_status = response.status if response else None
            self._inspect_redirect_chain(
                response,
                allowed_domains=project.allowed_domains,
                allow_local=cfg.allow_local,
                max_redirects=cfg.max_redirects,
            )

            final_url_raw = page.url
            validate_target_url(
                final_url_raw,
                allowed_domains=project.allowed_domains,
                allow_local=cfg.allow_local,
            )
            final_url = normalize_link(final_url_raw, final_url_raw) or final_url_raw
            self._wait_for_spa_readiness(page, timeout_ms=min(1500, cfg.timeout_ms))

            snapshot: AnalyzedPage = analyze_page(
                page,
                http_status,
                max_scrolls=cfg.max_scrolls,
            )

            if crashed:
                raise RuntimeError("Page crashed during DOM analysis.")

            classified_net = self._classify_network_errors(
                page_network_errors, project.allowed_domains
            )

            discovery_status = "discovered"
            failure_details: str | None = None
            if http_status in (401, 403) or snapshot.interactive_elements.get("has_captcha"):
                discovery_status = "auth_required"
                failure_details = (
                    "CAPTCHA / manual authentication required."
                    if snapshot.interactive_elements.get("has_captcha")
                    else f"HTTP {http_status} authentication required."
                )
            elif http_status is not None and http_status >= 400:
                discovery_status = "partial"
                failure_details = f"Page returned HTTP {http_status}."

            screenshot_ref: str | None = None
            if cfg.capture_screenshots:
                try:
                    shot_path = screenshot_dir / f"crawl_p{project.id}_{shot_index}.png"
                    shot_path.write_bytes(page.screenshot(full_page=False))
                    screenshot_ref = f"screenshots/{shot_path.name}"
                except Exception:
                    pass

            enriched = dict(snapshot.interactive_elements)
            enriched.update(
                {
                    "original_url": norm_current,
                    "final_url": final_url,
                    "discovery_status": discovery_status,
                    "crawl_depth": depth,
                    "parent_page": parent_url,
                    "console_errors": page_console_errors,
                    "network_errors": classified_net,
                    "screenshot_reference": screenshot_ref,
                    "discovery_timestamp": utc_now().isoformat(),
                    "failure_details": failure_details,
                }
            )

            entry = _CrawlEntry(
                original_url=norm_current,
                final_url=final_url,
                route_path=snapshot.route_path,
                title=snapshot.title,
                requires_auth=snapshot.requires_auth or discovery_status == "auth_required",
                http_status=http_status,
                discovery_status=discovery_status,
                crawl_depth=depth,
                parent_page=parent_url,
                interactive_elements=enriched,
                navigation_links=snapshot.navigation_links,
            )
            return entry, snapshot.navigation_links, context

        except TargetValidationError as exc:
            logger.warning("Blocked URL or redirect outside allowed target for %s: %s", norm_current, exc)
            parsed_err = urlparse(norm_current)
            entry = _CrawlEntry(
                original_url=norm_current,
                final_url=norm_current,
                route_path=parsed_err.path or "/",
                title=None,
                requires_auth=False,
                http_status=None,
                discovery_status="failed",
                crawl_depth=depth,
                parent_page=parent_url,
                interactive_elements={
                    "original_url": norm_current,
                    "final_url": norm_current,
                    "discovery_status": "failed",
                    "crawl_depth": depth,
                    "parent_page": parent_url,
                    "console_errors": page_console_errors,
                    "network_errors": self._classify_network_errors(
                        page_network_errors, project.allowed_domains
                    ),
                    "discovery_timestamp": utc_now().isoformat(),
                    "failure_details": str(exc),
                },
                navigation_links=[],
            )
            return entry, [], context
        except Exception as exc:
            classified = ErrorClassifier.classify(exc)
            logger.warning("Failed to inspect route %s (%s): %s", norm_current, classified.code, exc)
            parsed_err = urlparse(norm_current)
            entry = _CrawlEntry(
                original_url=norm_current,
                final_url=norm_current,
                route_path=parsed_err.path or "/",
                title=None,
                requires_auth=False,
                http_status=None,
                discovery_status="failed",
                crawl_depth=depth,
                parent_page=parent_url,
                interactive_elements={
                    "original_url": norm_current,
                    "final_url": norm_current,
                    "discovery_status": "failed",
                    "crawl_depth": depth,
                    "parent_page": parent_url,
                    "console_errors": page_console_errors,
                    "network_errors": self._classify_network_errors(
                        page_network_errors, project.allowed_domains
                    ),
                    "discovery_timestamp": utc_now().isoformat(),
                    "failure_details": f"[{classified.code}] {exc}",
                },
                navigation_links=[],
            )
            return entry, [], context
        finally:
            PageManager.close_page(page)

    def discover_project_pages(
        self,
        project: Project,
        start_url: str | None = None,
        config: CrawlConfig | None = None,
        progress_cb: Callable[[int, str], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> list[DiscoveredPage]:
        """Crawl authorized routes starting at start_url (or project.base_url) and persist to MySQL."""
        cfg = config or CrawlConfig()
        raw_seed = validate_target_url(
            start_url or project.base_url,
            allowed_domains=project.allowed_domains,
            allow_local=cfg.allow_local,
        )
        seed_url = normalize_link(raw_seed, raw_seed) or raw_seed

        entries: list[_CrawlEntry] = []
        visited: set[str] = set()
        recorded_final_urls: set[str] = set()
        queued: set[str] = {seed_url}
        queue: deque[tuple[str, int, str | None]] = deque([(seed_url, 0, None)])
        pagination_counts: dict[str, int] = {}
        rate_limiter = DomainRateLimiter(max_rps=cfg.requests_per_second)
        crawl_started = time.monotonic()
        state_lock = threading.Lock()
        work_cond = threading.Condition(state_lock)
        in_flight = 0

        storage_state_path, extra_headers = self._build_auth_context_options(project.id, cfg)

        if progress_cb:
            progress_cb(10, f"Launching browser for {seed_url}")

        browser_cfg = BrowserConfig(
            browser_type=cfg.browser,
            headless=True,
            viewport_width=cfg.viewport_width,
            viewport_height=cfg.viewport_height,
            navigation_timeout_ms=cfg.timeout_ms,
            element_timeout_ms=min(cfg.timeout_ms, 15000),
            record_video=False,
            record_trace=False,
            record_screenshots=cfg.capture_screenshots,
        )

        screenshot_dir = Path(settings.STORAGE_DIR).resolve() / "screenshots"
        if cfg.capture_screenshots:
            screenshot_dir.mkdir(parents=True, exist_ok=True)

        def _enqueue_links(links: list[str], next_depth: int, parent_final: str) -> None:
            if next_depth > cfg.max_depth:
                return
            for link in links:
                if link in visited or link in queued:
                    continue
                host = (urlparse(link).hostname or "").lower()
                if not is_domain_allowed(host, project.allowed_domains):
                    continue
                pag_key = self._pagination_key(link)
                if pag_key is not None:
                    seen_pag = pagination_counts.get(pag_key, 0)
                    if seen_pag >= cfg.max_pagination_per_path:
                        continue
                    pagination_counts[pag_key] = seen_pag + 1
                queued.add(link)
                queue.append((link, next_depth, parent_final))

        def _record_entry(entry: _CrawlEntry, links: list[str], depth: int) -> None:
            nonlocal in_flight
            with work_cond:
                visited.add(entry.final_url)
                if entry.final_url not in recorded_final_urls and len(entries) < cfg.max_pages:
                    recorded_final_urls.add(entry.final_url)
                    entries.append(entry)
                    _enqueue_links(links, depth + 1, entry.final_url)
                in_flight -= 1
                work_cond.notify_all()

        def _finish_skipped() -> None:
            nonlocal in_flight
            with work_cond:
                in_flight -= 1
                work_cond.notify_all()

        def _next_item() -> tuple[str, int, str | None, int] | None:
            nonlocal in_flight
            with work_cond:
                while True:
                    if (time.monotonic() - crawl_started) > cfg.max_duration_s:
                        work_cond.notify_all()
                        return None
                    if cancel_check and cancel_check():
                        work_cond.notify_all()
                        return None
                    if len(entries) >= cfg.max_pages:
                        work_cond.notify_all()
                        return None
                    while queue:
                        current_url, depth, parent_url = queue.popleft()
                        norm_current = normalize_link(current_url, current_url) or current_url
                        if norm_current in visited:
                            continue
                        visited.add(norm_current)
                        in_flight += 1
                        return norm_current, depth, parent_url, len(entries) + 1
                    if in_flight == 0:
                        work_cond.notify_all()
                        return None
                    work_cond.wait(timeout=0.1)

        concurrency = max(1, min(cfg.max_concurrent_pages, 3, cfg.max_pages))

        def _worker_loop() -> None:
            with BrowserManager(
                browser_type=cfg.browser,
                headless=True,
                default_timeout_ms=browser_cfg.element_timeout_ms,
                navigation_timeout_ms=cfg.timeout_ms,
            ) as engine:
                context = engine.new_context(
                    config=browser_cfg,
                    storage_state=storage_state_path,
                )
                if extra_headers:
                    context.set_extra_http_headers(extra_headers)

                while True:
                    item = _next_item()
                    if item is None:
                        break
                    norm_current, depth, parent_url, shot_idx = item

                    if progress_cb:
                        with state_lock:
                            pct = min(85, 10 + int((len(entries) / max(cfg.max_pages, 1)) * 75))
                            cnt = len(entries) + 1
                        progress_cb(pct, f"Crawling ({cnt}/{cfg.max_pages}): {norm_current[:100]}")

                    try:
                        validate_target_url(
                            norm_current,
                            allowed_domains=project.allowed_domains,
                            allow_local=cfg.allow_local,
                        )
                    except TargetValidationError:
                        logger.info("Skipping disallowed URL during crawl: %s", norm_current)
                        _finish_skipped()
                        continue

                    host = (urlparse(norm_current).hostname or "").lower()
                    rate_limiter.wait(host)
                    entry, links, context = self._crawl_single_page(
                        engine=engine,
                        context=context,
                        browser_cfg=browser_cfg,
                        storage_state_path=storage_state_path,
                        extra_headers=extra_headers,
                        project=project,
                        cfg=cfg,
                        norm_current=norm_current,
                        depth=depth,
                        parent_url=parent_url,
                        screenshot_dir=screenshot_dir,
                        shot_index=shot_idx,
                    )
                    _record_entry(entry, links, depth)

        try:
            if concurrency <= 1:
                _worker_loop()
            else:
                # Seed initial wave up to concurrency after first page or run parallel workers
                with ThreadPoolExecutor(max_workers=concurrency) as pool:
                    futures = [pool.submit(_worker_loop) for _ in range(concurrency)]
                    for fut in futures:
                        fut.result()
        finally:
            if entries:
                self.db.query(DiscoveredPage).filter(
                    DiscoveredPage.project_id == project.id
                ).delete(synchronize_session=False)

                records: list[DiscoveredPage] = []
                for item in entries:
                    record = DiscoveredPage(
                        project_id=project.id,
                        url=item.final_url,
                        route_path=item.route_path,
                        title=item.title[:255] if item.title else None,
                        requires_auth=item.requires_auth,
                        http_status=item.http_status,
                        interactive_elements=item.interactive_elements,
                        navigation_links=item.navigation_links,
                    )
                    self.db.add(record)
                    records.append(record)

                self.db.commit()
                for rec in records:
                    self.db.refresh(rec)

        return (
            self.db.query(DiscoveredPage)
            .filter(DiscoveredPage.project_id == project.id)
            .order_by(DiscoveredPage.id.asc())
            .all()
            if entries
            else []
        )
