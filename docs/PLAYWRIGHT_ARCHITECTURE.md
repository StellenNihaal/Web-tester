# Playwright Automation Architecture (`docs/PLAYWRIGHT_ARCHITECTURE.md`)

## 1. Modular Execution Pipeline

All browser automation runs strictly through synchronous Playwright (`sync_playwright()`) inside `backend/app/automation/`, using validated JSON actions (never arbitrary AI-generated code).

```mermaid
flowchart TB
    Executor["FrontendExecutor (frontend_executor.py)"] --> BrowserMgr["BrowserManager (browser_engine.py)"]
    BrowserMgr --> CtxMgr["BrowserContextManager"]
    CtxMgr --> PageMgr["PageManager + TelemetryCollector (telemetry.py)"]

    Executor --> Nav["NavigationService (playwright_services.py)"]
    Executor --> Recovery["ExecutionRecoveryService"]
    Recovery --> Actions["ActionExecutor & AssertionEngine"]
    Actions --> Locators["LocatorService (role -> label -> placeholder -> test_id -> text -> CSS -> xpath + self-heal)"]
    Executor --> Classifier["ErrorClassifier (13 granular error codes)"]
    Executor --> Evidence["EvidenceCollector (evidence_collector.py)"]
```

---

## 2. Key Architectural Guarantees
- **Browser & Context Isolation**: Each `TestCase` receives a fresh `BrowserContext` and `Page` via `BrowserContextManager` and `PageManager`; pages are never shared across independent tests.
- **Crash Recovery**: `ExecutionRecoveryService.recover_browser_if_needed()` checks `BrowserManager.is_healthy()` (`browser.is_connected()`) between tests and restarts crashed browsers cleanly.
- **Finite Timeouts (`config.py` / `ExecutionLimits`)**: Separate timeouts for launch (`30s`), navigation (`45s`), element detection (`15s`), action (`15s`), assertion (`15s`), and overall test (`180s`).
- **Telemetry & Evidence**: `TelemetryCollector` deduplicates and classifies console/network errors (`blocking_app_error`, `relevant_http_error`, `third_party_noise`, `optional_asset_noise`); `EvidenceCollector` stores screenshots, videos, and traces after context closure, preserving `TestResult` even if an artifact write fails.
