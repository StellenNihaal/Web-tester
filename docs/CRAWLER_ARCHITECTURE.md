# Crawler Architecture (`docs/CRAWLER_ARCHITECTURE.md`)

## 1. Fault-Tolerant Discovery Flow

Implemented in `backend/app/services/route_discovery.py` (`RouteDiscoveryService`, `CrawlConfig`) and `backend/app/services/website_analyzer.py` (`normalize_link`, `analyze_page`, `inspect_iframes`, `explore_infinite_scroll`).

```mermaid
flowchart TD
    Seed["Seed URL + Allowed Domains"] --> Validate1["validate_target_url (SSRF / Scheme / Allowlist)"]
    Validate1 --> Norm["normalize_link (Strip tracking params & fragments, preserve #/ SPA routes)"]
    Norm --> Queue["BFS Queue + Visited Set + DomainRateLimiter"]
    Queue --> Goto["Playwright page.goto (wait_until=domcontentloaded) + Redirect Check"]
    Goto --> Validate2["Re-validate Final URL after Redirects"]
    Validate2 --> Scroll["explore_infinite_scroll (bounded)"]
    Scroll --> DOM["analyze_page (Forms, Buttons, Visible Flags, Open Shadow DOM, Iframes)"]
    DOM --> Persist["Replace/Persist DiscoveredPage rows in MySQL"]
    Goto -->|"Page Error / Timeout"| Isolate["Mark failed/partial/auth_required & Continue Queue"]
```

---

## 2. Safety & Capabilities
- **Boundaries**: `max_depth`, `max_pages`, `max_duration_s`, `max_redirects`, `requests_per_second`, and SSRF blocking (`127.0.0.1`, private IPs, `169.254.169.254`) via `target_validation.py`.
- **Non-Destructive Discovery**: Never submits forms, clicks destructive controls, or bypasses CAPTCHA/OTP/MFA.
- **Note**: `MAX_CONCURRENT_PAGES_PER_CRAWL` is configurable, while `RouteDiscoveryService` currently processes queued URLs sequentially (`1` page at a time) inside its synchronous `BrowserManager` loop.
