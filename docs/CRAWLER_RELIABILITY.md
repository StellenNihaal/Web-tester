# Intelligent Website Crawler Reliability (`docs/CRAWLER_RELIABILITY.md`)

## 1. Overview
The Playwright website crawler (`backend/app/services/route_discovery.py` and `backend/app/services/website_analyzer.py`) has been upgraded to handle modern web applications, infinite scroll, pagination, iframes, open Shadow DOM, authentication profiles, SSRF boundaries, and per-page fault isolation.

---

## 2. URL Discovery & Normalization (`normalize_link`)
- Resolves relative URLs against the current page URL.
- Normalizes scheme and hostname to lowercase and strips default ports (`:80`, `:443`).
- Normalizes trailing slashes (`/about/` -> `/about`, preserving `/`).
- Preserves meaningful query parameters in canonical sorted order while stripping tracking parameters (`utm_*`, `fbclid`, `gclid`, `mc_cid`, `mc_eid`, `_ga`, `_gl`).
- Strips ordinary anchor fragments (`#top`) while preserving hash-based SPA routes (`#/dashboard`, `#!/settings`).
- Extracts `<link rel="canonical">` and JS-driven navigation attributes (`data-href`, `data-url`, `routerlink`, `ng-reflect-router-link`).
- Maintains `visited` and `queued` sets to prevent duplicate crawling, and detects redirect loops via `max_redirects`.

---

## 3. Crawl Boundaries & SSRF Safety
`CrawlConfig` enforces:
- `max_depth`, `max_pages`, `max_duration_s`, `max_redirects`, `max_concurrent_pages`, and `requests_per_second` (via `DomainRateLimiter`).
- `validate_target_url` validates the seed URL, every queued URL, and post-redirect `final_url` to block non-HTTP schemes, unauthorized domains, localhost/private IP ranges, and cloud metadata endpoints (`169.254.169.254`).
- Discovery never submits forms, clicks destructive controls, or bypasses CAPTCHA/OTP/MFA/paywalls.

---

## 4. Deep DOM, Iframes, Shadow DOM & Bounded Exploration
- **Interactive Elements**: Discovers links (internal/external, nav, JS-attributed), buttons (native, submit, `role="button"`, clickable controls) with locator candidates (`test_id`, `label`, `placeholder`, `css`), forms (labels, placeholders, types, required flags, `<select>` options, checkboxes, textareas, submit controls), and other controls (dropdowns, tabs, accordions, modal triggers, search fields, nav menus, pagination controls).
- **Open Shadow DOM**: Traverses open `shadowRoot` trees safely and explicitly reports `closed_shadow_accessible: false`.
- **Iframes (`inspect_iframes`)**: Inspects same-origin frames and records cross-origin or inaccessible frames without crashing.
- **Infinite Scroll & Pagination**: `explore_infinite_scroll` scrolls incrementally up to `max_scrolls` and stops after `no_growth_limit` consecutive checks without height growth; pagination links (`rel="next"`, `?page=...`) are queued up to `max_pages`.

---

## 5. Fault Isolation, Auth & Error Classification
- Each page runs in a fresh `PageManager` instance with console and network monitoring (`target_errors` vs `third_party_errors`).
- Supports `AuthProfile` (`storage_state`, bearer token, API key, custom headers) and marks `401`/`403` or CAPTCHA-gated pages as `auth_required` (`requires_auth=True`).
- Failing or timed-out pages record `discovery_status` (`discovered`, `partial`, `auth_required`, `failed`), `crawl_depth`, `parent_page`, `console_errors`, `network_errors`, `screenshot_reference` (when enabled), `discovery_timestamp`, and `failure_details`, and never terminate the rest of the crawl.
