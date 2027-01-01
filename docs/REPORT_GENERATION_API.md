# Test Execution Report Generation API (`docs/REPORT_GENERATION_API.md`)

This document specifies the Test Execution Reporting APIs implemented in `backend/app/api/reports.py` and `backend/app/services/report_generator.py`.

---

## 1. Authentication & Authorization

- All endpoints require authentication via `get_current_user` (Bearer JWT token in `Authorization: Bearer <token>`, or workspace dev user in local dev mode).
- Project-level authorization is enforced via `verify_project_access(project, current_user)`:
  - Workspace `admin` users or the project owner (`project.owner_id == current_user.id`) are permitted.
  - Non-owner users receive **`403 Forbidden`**.
- Evidence files (`/api/v1/evidence/{artifact_id}`) validate project ownership and ensure `file_path` resolves strictly inside `STORAGE_DIR`.
- Sensitive fields (passwords, `Authorization` headers, `Bearer`/`Basic` tokens, cookies, API keys) are recursively redacted to `"[REDACTED]"` in console logs, network errors, API request/response snapshots, and test steps.

---

## 2. Endpoints

| Method | Path | Purpose |
| :--- | :--- | :--- |
| `POST` | `/api/v1/runs/{run_id}/report` | Generate/sync confirmed bug records (idempotently) and return the full execution report |
| `GET` | `/api/v1/runs/{run_id}/report` | Retrieve the detailed execution report by execution ID (`run_id`) |
| `GET` | `/api/v1/projects/{project_id}/execution-reports` | List execution report summaries for a project with optional filters |
| `GET` | `/api/v1/runs/{run_id}/report/results` | Retrieve individual test case results for an execution (`?status=`) |
| `GET` | `/api/v1/runs/{run_id}/report/export` | Export an execution report as `pdf`, `csv`, or `json` |
| `GET` | `/api/v1/evidence/{artifact_id}` | Stream an authorized screenshot, video, or Playwright trace file |

---

## 3. Request Parameters & Filtering

### `GET /api/v1/projects/{project_id}/execution-reports`
Query parameters (all optional):
- `status`: Filter by overall execution status (`queued`, `running`, `completed`, `partially_completed`, `failed`, `cancelled`)
- `execution_type`: Filter by module type (`frontend`, `backend`, `combined`)
- `date_from`: ISO-8601 datetime lower bound on `TestRun.created_at`
- `date_to`: ISO-8601 datetime upper bound on `TestRun.created_at`

### `GET /api/v1/runs/{run_id}/report/results`
Query parameters:
- `status` (optional): `passed` | `failed` | `blocked` | `skipped`

### `GET /api/v1/runs/{run_id}/report/export`
Query parameters:
- `format`: `pdf` (default) | `csv` | `json`

---

## 4. Response Structure (`ExecutionReportResponse`)

```json
{
  "summary": {
    "execution_id": 28,
    "project_id": 64,
    "project_name": "Sample Project",
    "website_url": "https://example.com",
    "environment": "staging",
    "execution_type": "frontend",
    "start_time": "2026-12-08T13:07:12",
    "end_time": "2026-12-08T13:07:19",
    "total_duration_ms": 5807,
    "overall_status": "completed",
    "timing": {
      "queue_wait_ms": 1200,
      "overall_execution_duration_ms": 5807,
      "sum_test_durations_ms": 1420,
      "browser_and_overhead_ms": 4387
    }
  },
  "statistics": {
    "total_test_cases": 2,
    "executed_test_cases": 2,
    "passed_tests": 1,
    "failed_tests": 1,
    "blocked_tests": 0,
    "skipped_tests": 0,
    "inconclusive_tests": 0,
    "infrastructure_errors": 0,
    "confirmed_bugs": 1,
    "suspected_failures": 0,
    "pass_percentage": 50.0,
    "failure_percentage": 50.0
  },
  "test_case_results": [
    {
      "test_result_id": 43,
      "test_case_id": 96,
      "test_code": "FE-101",
      "test_title": "Login page loads",
      "test_type": "frontend",
      "priority": "P0",
      "execution_status": "passed",
      "failure_category": "PASSED",
      "relevant_action": "navigate",
      "started_at": "2026-12-08T13:07:12.100000",
      "ended_at": "2026-12-08T13:07:12.520000",
      "preconditions": ["Browser open"],
      "test_steps": [{"action": "navigate", "url": "/login"}],
      "step_outcomes": ["passed"],
      "expected_result": "Login form visible",
      "actual_result": "Login form visible",
      "error_message": null,
      "explanation": null,
      "execution_duration_ms": 420,
      "related_target": "/login",
      "screenshot_references": [],
      "video_reference": null,
      "trace_reference": null,
      "evidence": {
        "screenshots": [],
        "videos": [],
        "traces": [],
        "console_logs": [],
        "network_errors": [],
        "api_request": null,
        "api_response": null
      }
    }
  ],
  "bugs_and_failures": {
    "failed_test_cases": [],
    "confirmed_bugs": [],
    "suspected_failures": []
  },
  "generated_at": "2026-12-08T13:15:00"
}
```

### Failure Classification & Confirmed Bugs vs. Suspected Failures
Each test case result is assigned a `failure_category`:
- **`PASSED`**: All required assertions passed.
- **`CONFIRMED_BUG`**: A `failed` test with a `BugReport` that is proven. For frontend tests (`app/services/bug_evidence.py`) proof is a server error (5xx) or a script error of the website, a page that is too wide at phone size, a change that the website said it saved but did not keep, or a person who set the bug to `acknowledged` (shown as "confirmed"). `BugReportResponse.confirmation` gives the reason. Failed backend tests count as confirmed as before.
- **`SUSPECTED_FAILURE`**: Any other `failed` test: a possible bug. A failed check alone can also be a mistake in the test. This is decided when a report is read, so it also applies to older runs.
- **`BLOCKED`**: An `error` test blocked by navigation timeouts (e.g., `Page.goto: Timeout ...`), locator timeouts, authentication issues, or environment restrictions. Blocked tests never automatically create `BugReport`s. A page of the website that answers with an internal error (HTTP 500 and above) is not blocked: the test is `failed` with `error_code` `server_error`, and no opinion of the AI changes that. HTTP 429, 502, 503 and 504 (overloaded or down for the moment) and 404 stay blocked.
- **`INFRASTRUCTURE_ERROR`**: An `error` test caused by browser/context crashes, Playwright/worker failures, or network connection refusals.
- **`SKIPPED`**: Skipped during execution.
- **`INCONCLUSIVE`**: Planned tests not executed (e.g., cancelled/interrupted runs) or results with insufficient evidence.

### Execution Timing Breakdown
`summary.timing` reports actual observed durations separately without altering numbers:
- `queue_wait_ms`: `TestRun.started_at - TestRun.created_at`
- `overall_execution_duration_ms`: `TestRun.finished_at - TestRun.started_at`
- `sum_test_durations_ms`: Sum of `TestResult.duration_ms` across executed tests
- `browser_and_overhead_ms`: `overall_execution_duration_ms - sum_test_durations_ms` (browser initialization, teardown, and worker overhead)

---

## 5. Export Functionality

- **PDF (`format=pdf`)**: Returns `application/pdf` with `Content-Disposition: attachment; filename="execution_{run_id}_report.pdf"`: an A4 report with the verdict, each problem with its screenshot, and a table of all tests. It contains screenshots of the website, also of pages behind the login. Videos, traces and full messages stay in the online report and the JSON export.
  1. Execution overview
  2. Test statistics
  3. Test result distribution bar chart
  4. Execution timing information
  5. Individual test case details
  6. Failed and blocked test analysis
  7. Confirmed bugs and suspected failures
  8. Screenshots and evidence references
- **CSV (`format=csv`)**: Returns `text/csv; charset=utf-8` with `Content-Disposition: attachment; filename="execution_{run_id}_report.csv"` containing one row per executed test case (or a summary row if zero results exist).
- **JSON (`format=json`)**: Returns `application/json` with `Content-Disposition: attachment; filename="execution_{run_id}_report.json"`.

---

## 6. Error Responses

All errors use the standard `ErrorResponse` envelope:

| Status | Condition |
| :--- | :--- |
| `401 Unauthorized` | Missing or invalid authentication token (when auth enforcement is active) |
| `403 Forbidden` | Authenticated user does not own the project and is not an admin |
| `404 Not Found` | `run_id`, `project_id`, or `artifact_id` does not exist |
| `422 Unprocessable Content` | Invalid query parameters (e.g., unsupported `format` or `status`) |
