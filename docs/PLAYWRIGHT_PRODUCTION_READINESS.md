# Playwright Production Readiness & Reliability Report (`docs/PLAYWRIGHT_PRODUCTION_READINESS.md`)

## 1. Hardening Summary

### A. Background Job & Worker Controls
- **Persistent Job State**: `BackgroundJob` records in MySQL track `queued`, `running`, `completed`, `failed`, and `cancelled` independently of frontend navigation or browser refresh.
- **Idempotency & Progress**: `_mark_job_started` skips already `completed` or `cancelled` jobs; `_update_job_progress` enforces monotonic progress updates.
- **Celery Worker Limits** (`backend/app/workers/celery_app.py`, `backend/app/config.py`):
  - `task_acks_late = True`, `task_reject_on_worker_lost = True`, `worker_prefetch_multiplier = 1`
  - `worker_max_memory_per_child = WORKER_MAX_MEMORY_PER_CHILD_KB` (512 MB default)
  - `task_time_limit = MAX_EXECUTION_DURATION_S` (600 s default)
  - Configurable concurrency caps (`MAX_CONCURRENT_CRAWL_JOBS`, `MAX_CONCURRENT_BROWSER_INSTANCES`, `MAX_CONCURRENT_PAGES_PER_CRAWL`, `MAX_CONCURRENT_EXECUTIONS`, `MAX_BROWSER_CONTEXTS_PER_WORKER`).

### B. Crash Recovery, Network Resilience & Artifact Isolation
- **Browser Crash Recovery**: `BrowserManager.is_healthy()` + `ExecutionRecoveryService.recover_browser_if_needed()` restart disconnected/crashed browsers between isolated test cases so remaining tests continue.
- **Network Resilience**: `compute_backoff_seconds` applies bounded exponential backoff with random jitter and honors numeric `Retry-After` headers for transient `429`/`502`/`503`/`504` responses, while permanent `401`/`403`/`404` and DNS/TLS failures fail fast without infinite retries.
- **Artifact Failure Isolation**: Screenshot, trace, and video persistence in `FrontendExecutor._execute_single_test` is individually guarded so storage errors are recorded in `response_snapshot.artifact_errors` without losing the `TestResult` in MySQL, and temporary `pw_run_*` directories are always cleaned up in `finally`.

### C. Observability & 10-Category Failure Taxonomy
- Structured completion logs emit `project_id`, `execution_id`, `test_case_id`, `browser`, `status`, `duration_ms`, `retry_count`, `error_category`, `worker_pid`, and `page_url`, filtered by `SecretRedactionFilter`.
- `/health` reports `database`, `redis`, `celery`, `storage`, and `playwright` component health.
- `ClassifiedError.detailed_category` separates `application_defect`, `test_definition_error`, `locator_failure`, `navigation_failure`, `authentication_failure`, `network_failure`, `browser_infrastructure_failure`, `worker_failure`, `artifact_storage_failure`, and `inconclusive_failure`.

---

## 2. Prioritized Remaining Issues
1. **P1 — Multi-Page Crawl Concurrency**: `MAX_CONCURRENT_PAGES_PER_CRAWL` is configurable, while `RouteDiscoveryService` currently crawls queued URLs sequentially (`1` page at a time) inside the single synchronous `BrowserManager` loop.
2. **P1 — Active Background Worker Process Verification**: `/health` inspects live Celery workers via `celery_app.control.inspect`; in environments where Redis or Celery workers are stopped, background tasks require starting Redis and the Celery worker separately.
3. **P2 — Cross-Origin Iframe & Closed Shadow DOM**: Cross-origin iframes and closed Shadow DOM cannot be inspected due to browser security boundaries and are explicitly recorded as inaccessible rather than fabricated.
4. **P2 — External Target Latency**: External internet targets with slow TTFB or heavy client bundles (e.g., `http://qwaiting.com/` multi-page runs) can still exceed short per-run time budgets if `max_navigation_retries` and `navigation_timeout_ms` are triggered across many pages.
