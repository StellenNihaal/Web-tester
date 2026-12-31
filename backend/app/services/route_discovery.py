import logging
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlparse

from playwright.sync_api import Error as PlaywrightError
from sqlalchemy.orm import Session

from app.automation.browser_engine import BrowserConfig, BrowserManager, PageManager
from app.automation.playwright_services import ErrorClassifier, ExecutionRecoveryService
from app.config import settings
from app.database.base import utc_now
from app.models.auth_profile import AuthProfile
from app.models.discovery import CrawlBatch, DiscoveredPage
from app.models.project import Project
from app.security.credential_vault import decrypt_credentials
from app.security.execution_policy import DomainRateLimiter
from app.security.target_validation import TargetValidationError, is_domain_allowed, validate_target_url
from app.services.live_view import show as show_live
from app.services.page_classifier import classify_page
from app.services.page_panels import explore_panels, mark_opened_fields
from app.services.website_analyzer import AnalyzedPage, analyze_page, normalize_link

logger = logging.getLogger(__name__)

# Opening one of these while signed in would end the session or could delete something.
_UNSAFE_WHEN_SIGNED_IN_RE = re.compile(
    r"[/=](log[-_]?out|sign[-_]?out|sign[-_]?off|delete|destroy|remove|deactivate|unsubscribe)\b", re.IGNORECASE
)


_FORM_PAGE_RE = re.compile(r"[/_-](create|add|new|edit|register|settings?)\b|/(create|add|new|edit)[-_]", re.IGNORECASE)
_RECORD_ID_RE = re.compile(r"/(\d+|[0-9a-f]{8}-[0-9a-f-]{27}|[0-9a-f]{24})(?=/|$)", re.IGNORECASE)


def _kind_of_page(url: str) -> str | None:
    """One value for all pages that show different records: /staff/view/404 and /staff/view/405. Else None."""
    path = urlparse(url).path
    kind = _RECORD_ID_RE.sub("/{id}", path)
    return kind if kind != path else None


def _folder_of(url: str) -> str | None:
    """https://a.com/blog/my-post -> https://a.com/blog. None for top-level pages."""
    parsed = urlparse(url)
    folder = parsed.path.rstrip("/").rpartition("/")[0]
    return f"{parsed.netloc}{folder}" if folder else None


def _area_of(url: str) -> str | None:
    """The part of a site a page belongs to: https://a.com/dashboard/billing -> https://a.com/dashboard/"""
    parsed = urlparse(url)
    section = parsed.path.strip("/").split("/")[0]
    return f"{parsed.scheme}://{parsed.netloc}/{section}/" if section else None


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
    # Crawl without the login first, then with it from this page on (see AuthPreparationService).
    signed_in_start_url: str | None = None
    # Only a few examples of pages that repeat (records, blog posts), so a crawl ends by itself.
    skip_repeated_pages: bool = False
    max_visitor_pages: int | None = None  # the part of max_pages for the crawl without the login
    max_visitor_duration_s: int | None = None  # for that crawl, and again for checking which pages need the login
    # Open the panels, tabs and pop-ups of a page to see the fields they hold (see page_panels). Changes nothing.
    explore_panels: bool = True
    live_view: Path | None = None  # see live_view.py

    @classmethod
    def automatic(cls, **options: Any) -> "CrawlConfig":
        """Follow every link until no new kind of page is left. The limits only stop endless sites.

        All parts together stay below the time limit of the crawl job (see crawl_website_job_task).
        """
        return cls(
            max_depth=10,
            max_pages=300,
            max_visitor_pages=30,
            max_duration_s=2100,
            max_visitor_duration_s=480,
            timeout_ms=30000,
            skip_repeated_pages=True,
            **options,
        )


_MAX_PAGES_PER_FOLDER = 8  # with skip_repeated_pages, outside the signed-in area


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
        self.pages_left = False  # whether the last crawl stopped at a limit with links still to visit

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
    def _wait_for_first_data(page: Any, timeout_ms: int = 3000) -> None:
        """Let the page finish what it loads after opening: lists fill, and parts the login may not use are hidden.
        Read too early, a button hidden a moment later is noted as visible and the tests cannot reach it."""
        try:
            page.wait_for_load_state("networkidle", timeout=timeout_ms)
        except Exception:
            pass  # a page that keeps loading (a chat, live numbers) is read as it is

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
            self._wait_for_first_data(page, timeout_ms=min(3000, cfg.timeout_ms))
            if cfg.live_view is not None:
                show_live(page, cfg.live_view)

            snapshot: AnalyzedPage = analyze_page(
                page,
                http_status,
                max_scrolls=cfg.max_scrolls,
            )

            if crashed:
                raise RuntimeError("Page crashed during DOM analysis.")

            panels: list[dict[str, Any]] = []
            if cfg.explore_panels and http_status is not None and http_status < 400:
                try:
                    panels = explore_panels(page, final_url_raw, snapshot.interactive_elements, timeout_ms=cfg.timeout_ms)
                except Exception as exc:  # noqa: BLE001 - looking inside only adds to what was found
                    logger.warning("Could not look inside the panels of %s: %s", norm_current, exc)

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
            if panels:
                mark_opened_fields(enriched, panels)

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
        seed = start_url or project.base_url
        entries: list[_CrawlEntry] = []
        pages: list[DiscoveredPage] = []
        self.pages_left = False
        try:
            if cfg.auth_profile_id is None or cfg.signed_in_start_url is None:
                self._crawl(project, [seed], cfg, entries, progress_cb, cancel_check)
            else:
                self._crawl_signed_out_and_in(project, seed, cfg, entries, progress_cb, cancel_check)
        finally:
            if entries:
                pages = self._save_pages(project, seed, entries)
        return pages

    def _crawl_signed_out_and_in(
        self,
        project: Project,
        seed: str,
        cfg: CrawlConfig,
        entries: list[_CrawlEntry],
        progress_cb: Callable[[int, str], None] | None,
        cancel_check: Callable[[], bool] | None,
    ) -> None:
        """Crawl as a visitor, then as the signed-in user: a signed-in site often hides its login and sign-up pages."""
        assert cfg.signed_in_start_url is not None
        public: list[_CrawlEntry] = []
        signed_in: list[_CrawlEntry] = []
        open_to_all: set[str] = set()
        try:
            visitor_pages = cfg.max_visitor_pages or (cfg.max_pages + 1) // 2
            visitor_cfg = replace(
                cfg,
                auth_profile_id=None,
                max_pages=visitor_pages,
                max_duration_s=cfg.max_visitor_duration_s or cfg.max_duration_s,
            )
            self._crawl(project, [seed], visitor_cfg, public, progress_cb, cancel_check)
            by_url = {e.final_url: e for e in public}
            landing = normalize_link(cfg.signed_in_start_url, cfg.signed_in_start_url)

            def is_new(entry: _CrawlEntry) -> bool:
                if entry.discovery_status == "failed":
                    return entry.final_url not in by_url
                seen = by_url.get(entry.final_url)
                # The same address can show a login form to visitors and the real page to the user.
                return seen is None or (
                    not entry.requires_auth and (seen.requires_auth or entry.final_url == landing)
                )

            remaining = cfg.max_pages - len(public)
            if remaining > 0 and not (cancel_check and cancel_check()):
                self._crawl(
                    project,
                    [cfg.signed_in_start_url, seed],
                    replace(cfg, max_pages=remaining),
                    signed_in,
                    progress_cb,
                    cancel_check,
                    keep=is_new,
                    first=_area_of(cfg.signed_in_start_url),
                )
                if progress_cb:
                    progress_cb(88, "Checking which pages really need the login")
                unseen = [e for e in signed_in if e.final_url not in by_url and e.discovery_status == "discovered"]
                open_to_all = self._opens_without_login(project, unseen, visitor_cfg, cancel_check)
        finally:
            for entry in public:
                entry.interactive_elements["access"] = "public"
            for entry in signed_in:
                if entry.final_url in open_to_all:
                    entry.interactive_elements["access"] = "public"
                    continue
                entry.interactive_elements["access"] = "authenticated"
                entry.requires_auth = True
            entries.extend(public + signed_in)

    @staticmethod
    def _opens_without_login(
        project: Project,
        pages: list[_CrawlEntry],
        cfg: CrawlConfig,
        cancel_check: Callable[[], bool] | None,
    ) -> set[str]:
        """The addresses that show a visitor the same page; the others lead to a login or refuse.

        Pages that are not checked in time stay marked as needing the login.
        """
        found: set[str] = set()
        if not pages:
            return found
        limiter = DomainRateLimiter(max_rps=cfg.requests_per_second)
        with BrowserManager(browser_type=cfg.browser, headless=True, navigation_timeout_ms=cfg.timeout_ms) as engine:
            page = engine.new_page(engine.new_context())
            started = time.monotonic()
            for entry in pages:
                if (cancel_check and cancel_check()) or time.monotonic() - started > cfg.max_duration_s:
                    break
                limiter.wait((urlparse(entry.final_url).hostname or "").lower())
                try:
                    response = page.goto(entry.final_url, wait_until="domcontentloaded", timeout=cfg.timeout_ms)
                    if response is not None and response.status >= 400:
                        continue
                    # Single-page apps send visitors to the login a moment after loading.
                    for _ in range(10):
                        same = normalize_link(page.url, page.url) == entry.final_url
                        if not same or page.locator('input[type="password"]:visible').count() > 0:
                            break
                        page.wait_for_timeout(250)
                    else:
                        if page.title().strip() == (entry.title or "").strip():
                            found.add(entry.final_url)
                except PlaywrightError:
                    continue  # not shown to be public, so it stays marked as needing the login
        return found

    def _crawl(
        self,
        project: Project,
        seeds: list[str],
        cfg: CrawlConfig,
        entries: list[_CrawlEntry],
        progress_cb: Callable[[int, str], None] | None,
        cancel_check: Callable[[], bool] | None,
        *,
        keep: Callable[[_CrawlEntry], bool] | None = None,
        first: str | None = None,
    ) -> None:
        """Walk the site breadth-first from `seeds` and add the pages that `keep` accepts to `entries`.

        Pages whose address starts with `first` are visited before all others.
        """
        seed_urls: list[str] = []
        for seed in seeds:
            validated = validate_target_url(
                seed,
                allowed_domains=project.allowed_domains,
                allow_local=cfg.allow_local,
            )
            normalized = normalize_link(validated, validated) or validated
            if normalized not in seed_urls:
                seed_urls.append(normalized)
        seed_url = seed_urls[0]

        visited: set[str] = set()
        recorded_final_urls: set[str] = set()
        queued: set[str] = set(seed_urls)
        queue: deque[tuple[str, int, str | None]] = deque((url, 0, None) for url in seed_urls)
        pagination_counts: dict[str, int] = {}
        kinds_queued: set[str] = set()
        folder_counts: dict[str, int] = {}
        rate_limiter = DomainRateLimiter(max_rps=cfg.requests_per_second)
        crawl_started = time.monotonic()
        state_lock = threading.Lock()
        work_cond = threading.Condition(state_lock)
        in_flight = 0
        signed_in = cfg.auth_profile_id is not None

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

        def _outside(url: str) -> bool:
            return first is not None and not f"{url}/".startswith(first)

        def _is_repeated(link: str) -> bool:
            """Whether enough pages like this one are queued already. If not, counts it."""
            kind = _kind_of_page(link)
            if kind is not None:
                if kind in kinds_queued:
                    return True
                kinds_queued.add(kind)
            folder = _folder_of(link)
            # Inside an application every page of a folder is a different screen.
            if folder is not None and (not signed_in or _outside(link)):
                if folder_counts.get(folder, 0) >= _MAX_PAGES_PER_FOLDER:
                    return True
                folder_counts[folder] = folder_counts.get(folder, 0) + 1
            return False

        def _enqueue_links(links: list[str], next_depth: int, parent_final: str) -> None:
            if next_depth > cfg.max_depth:
                return
            for link in links:
                if link in visited or link in queued:
                    continue
                host = (urlparse(link).hostname or "").lower()
                if not is_domain_allowed(host, project.allowed_domains):
                    continue
                if cfg.auth_profile_id is not None and _UNSAFE_WHEN_SIGNED_IN_RE.search(link):
                    continue
                pag_key = self._pagination_key(link)
                if pag_key is not None:
                    seen_pag = pagination_counts.get(pag_key, 0)
                    if seen_pag >= cfg.max_pagination_per_path:
                        continue
                    pagination_counts[pag_key] = seen_pag + 1
                if cfg.skip_repeated_pages and _is_repeated(link):
                    continue
                queued.add(link)
                queue.append((link, next_depth, parent_final))
            # With a page limit, one record of each kind and the pages with forms tell more than the 20th record.
            kinds_seen = {_kind_of_page(url) for url in visited}
            ordered = []
            for item in queue:
                kind = _kind_of_page(item[0])
                repeated = kind is not None and kind in kinds_seen
                kinds_seen.add(kind)
                ordered.append(((_outside(item[0]), repeated, signed_in and not _FORM_PAGE_RE.search(item[0])), item))
            ordered.sort(key=lambda entry: entry[0])
            queue.clear()
            queue.extend(item for _, item in ordered)

        def _record_entry(entry: _CrawlEntry, links: list[str], depth: int) -> None:
            nonlocal in_flight
            with work_cond:
                visited.add(entry.final_url)
                if entry.final_url not in recorded_final_urls and len(entries) < cfg.max_pages:
                    recorded_final_urls.add(entry.final_url)
                    if keep is None or keep(entry):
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
                        self.pages_left = self.pages_left or bool(queue)
                        work_cond.notify_all()
                        return None
                    if cancel_check and cancel_check():
                        work_cond.notify_all()
                        return None
                    if len(entries) >= cfg.max_pages:
                        self.pages_left = self.pages_left or bool(queue)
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
                        count = f"page {cnt}" if cfg.skip_repeated_pages else f"({cnt}/{cfg.max_pages})"
                        progress_cb(pct, f"Crawling {count}: {norm_current[:100]}")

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

        if concurrency <= 1:
            _worker_loop()
        else:
            # Seed initial wave up to concurrency after first page or run parallel workers
            with ThreadPoolExecutor(max_workers=concurrency) as pool:
                futures = [pool.submit(_worker_loop) for _ in range(concurrency)]
                for fut in futures:
                    fut.result()

    def _save_pages(self, project: Project, start_url: str, entries: list[_CrawlEntry]) -> list[DiscoveredPage]:
        """Save this crawl as a new batch. Earlier batches keep their own pages."""
        batch = CrawlBatch(project_id=project.id, start_url=start_url[:1024], page_count=len(entries))
        self.db.add(batch)
        self.db.flush()
        pages = [
            DiscoveredPage(
                project_id=project.id,
                crawl_batch_id=batch.id,
                url=item.final_url,
                route_path=item.route_path,
                title=item.title[:255] if item.title else None,
                requires_auth=item.requires_auth,
                http_status=item.http_status,
                interactive_elements=item.interactive_elements,
                navigation_links=item.navigation_links,
            )
            for item in entries
        ]
        for page in pages:
            page.category = classify_page(page)
        self.db.add_all(pages)
        self.db.commit()
        return pages
