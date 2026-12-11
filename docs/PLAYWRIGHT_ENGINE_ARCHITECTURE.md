# Playwright Automation Engine Architecture (`docs/PLAYWRIGHT_ENGINE_ARCHITECTURE.md`)

## 1. Overview
The Playwright execution foundation in `backend/app/automation/` is organized into single-responsibility synchronous services so frontend test runs are isolated, fault-tolerant, and resilient against real-world websites.

---

## 2. Service Responsibilities

| Component | Location | Responsibility |
| :--- | :--- | :--- |
| `BrowserConfig` | `backend/app/automation/browser_engine.py` | Immutable configuration for browser engine (`chromium`, `firefox`, `webkit`), desktop/mobile/custom viewport, `device_scale_factor`, `locale`, `timezone_id`, `user_agent`, `ignore_https_errors`, screenshot/video/trace toggles, and bounded timeouts. |
| `BrowserManager` (`BrowserEngine`) | `backend/app/automation/browser_engine.py` | Launches synchronous Playwright (`sync_playwright()`), enforces finite launch timeouts, checks browser health (`is_connected()`), restarts crashed/disconnected browsers (`restart()` / `ensure_healthy()`), and closes all contexts/processes in `finally`. |
| `BrowserContextManager` | `backend/app/automation/browser_engine.py` | Opens an isolated `BrowserContext` per test case (with optional `storage_state`), starts tracing, and stops tracing + closes the context in `finally` so Playwright videos and traces finalize before artifact registration. |
| `PageManager` | `backend/app/automation/browser_engine.py` | Creates a dedicated `Page` per test case (never shared across independent tests), attaches console/pageerror/response/requestfailed/crash listeners, and closes pages cleanly in `finally`. |
| `NavigationService` | `backend/app/automation/playwright_services.py` | Navigates using `domcontentloaded` (default) or `load` (when configured) without blindly waiting for `networkidle`, validates redirect URLs, detects HTTP 4xx/5xx, DNS/TLS errors, and empty partial loads, supports `ready_selector` / `ready_check`, and retries transient navigation failures (max 2 retries). |
| `LocatorService` | `backend/app/automation/playwright_services.py` | Resolves elements in priority order (`get_by_role`, `get_by_label`, `get_by_placeholder`, unambiguous `get_by_text`, `get_by_test_id`, verified CSS selector, `alternative_selectors`, and `page.frames` iframes), verifies `attached -> visible -> enabled`, and detects desktop-hidden mobile controls early. |
| `ActionExecutor` | `backend/app/automation/playwright_services.py` | Executes `navigate`, `click`, `fill`, `select`, `check`, `uncheck`, `press`, `wait_for_selector`, and `check_responsive` with `action_timeout_ms`. |
| `AssertionEngine` | `backend/app/automation/playwright_services.py` | Executes `assert_visible`, `assert_text`, `assert_url`, `assert_title`, and post-run console/5xx checks with `assertion_timeout_ms`. |
| `ErrorClassifier` | `backend/app/automation/playwright_services.py` | Classifies `TimeoutError`, `TargetClosedError`, browser disconnection, navigation/network errors, locator errors, strict mode violations, `Frame detached`, `Execution context destroyed`, page crashes, JS errors, and worker interruptions (`KeyboardInterrupt`/`SystemExit`) while preserving the original exception type and message. |
| `ExecutionRecoveryService` | `backend/app/automation/playwright_services.py` | Retries only transient step failures (never deterministic assertions or viewport mismatches) and restarts unhealthy browsers between isolated test cases. |
| `EvidenceCollector` | `backend/app/automation/evidence_collector.py` | Persists finalized screenshots, videos, and Playwright traces in `storage/` and registers `EvidenceArtifact` records in MySQL. |

---

## 3. Configurable Timeouts (`backend/app/config.py` & `ExecutionLimits`)

Unlimited timeouts are disallowed (`BrowserManager` validates positive finite values).

| Operation | Setting / Field | Default |
| :--- | :--- | ---: |
| Browser launch | `BROWSER_LAUNCH_TIMEOUT_MS` / `browser_launch_timeout_ms` | 30,000 ms (30s) |
| Navigation | `NAVIGATION_TIMEOUT_MS` / `navigation_timeout_ms` | 45,000 ms (45s) |
| Element detection | `ELEMENT_TIMEOUT_MS` / `element_timeout_ms` | 15,000 ms (15s) |
| Click / fill action | `ACTION_TIMEOUT_MS` / `action_timeout_ms` | 15,000 ms (15s) |
| Assertion | `ASSERTION_TIMEOUT_MS` / `assertion_timeout_ms` | 15,000 ms (15s) |
| Individual test | `TEST_TIMEOUT_S` / `test_timeout_s` | 120 s |
| Individual crawl page | `CRAWL_PAGE_TIMEOUT_MS` / `crawl_page_timeout_ms` | 60,000 ms (60s) |

---

## 4. Verification
Automated test coverage in:
- `backend/tests/test_playwright_engine.py`: browser launch failure handling, finite timeout validation, isolated context/page cleanup, video/trace finalization, browser crash recovery (`restart()`), `domcontentloaded` resilience against continuous background polling, navigation timeout handling, and `ErrorClassifier` exception mapping.
- `backend/tests/test_playwright_reliability.py`: navigation HTTP error detection, transient retry tracking, multi-strategy locator priority, iframe fallback, and desktop-hidden mobile selector detection.
