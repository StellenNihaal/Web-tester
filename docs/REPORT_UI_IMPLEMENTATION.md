# Test Execution Reports UI Implementation (`docs/REPORT_UI_IMPLEMENTATION.md`)

> **Moved.** The separate testing modules no longer exist. The report of a run is now the tab `report` of a project (`components/project/RunReport.tsx`), past runs are the tab `runs`, and bugs the tab `bugs`; the list of reports is gone because Test Runs leads to each report. Old addresses lead there. The page names, routes and checks below describe the first version. See [FRONTEND_ARCHITECTURE.md](FRONTEND_ARCHITECTURE.md).

This document summarizes the React/TypeScript/Vite implementation of the **Test Execution Reports UI**, its integration with the FastAPI reporting APIs, browser verification results, and remaining limitations.

---

## 1. Completed Pages & Components

### A. API Client (`frontend/dashboard/src/api/reportsApi.ts`)
- Added TypeScript interfaces matching backend Pydantic schemas (`ExecutionSummary`, `TestStatistics`, `RedactedEvidenceItem`, `ExecutionEvidenceBundle`, `ExecutionTestCaseResult`, `ConfirmedBugSummary`, `SuspectedFailureSummary`, `ExecutionReportResponse`, `ExecutionReportListItem`).
- Added API functions:
  - `listProjectExecutionReports(projectId, filters)` → `GET /api/v1/projects/{project_id}/execution-reports`
  - `generateExecutionReport(runId)` → `POST /api/v1/runs/{run_id}/report`
  - `getExecutionReport(runId)` → `GET /api/v1/runs/{run_id}/report`
  - `getExecutionReportResults(runId, status?)` → `GET /api/v1/runs/{run_id}/report/results`
  - Uses `fetchAuthorizedBlob` for authorized PDF/CSV export downloads and protected evidence media (`video/webm`, `image/png`, Playwright `trace.zip`).

### B. Reports Listing Page (`frontend/dashboard/src/pages/ExecutionReportsPage.tsx`)
- Route: `/frontend-testing/reports` and `/backend-testing/reports` (step 5, **Reports**, of each testing module). `/execution-reports` redirects to the frontend one.
- Displays execution reports across all accessible projects or a single selected project.
- Columns: Report ID, Project, Website URL, Type (`frontend` / `backend` / `combined`), Execution Date, Total, Passed, Failed, Overall Status, and **View Report** action.
- Filters & Controls: Search (ID / project / URL), Project filter, Execution Type filter, Status filter, Date Range (`From` / `To`), Refresh, Summary StatCards, and pagination (10 items/page).
- Handles loading (`LoadingState`), error alerts, and empty states.

### C. Individual Report Details Page (`frontend/dashboard/src/pages/ExecutionReportDetailPage.tsx`)
- Route: `/execution-reports/:runId` (also linked via **View Full Report** on `ExecutionDetailPage.tsx`).
- **Header:** Project name, Website URL, Execution ID, Start Date/Time, Duration, Execution Type & Overall Status badges, **Back**, **View Execution History**, **Refresh**, **Export CSV**, and **Download PDF**.
- **Overview Tab:** 6 StatCards (Total Tests, Passed, Failed, Blocked, Skipped, Inconclusive), proportional visual **Test Result Distribution** bar chart with pass/failure percentages, and environment/browser/viewport details.
- **Test Results Tab:** Searchable and status-filterable results table (`passed`, `failed`, `blocked`, `skipped`) with color-coded badges and **Details** panel displaying Preconditions, Test Steps, Expected vs. Actual results, Error Details, and redacted Backend API Request/Response payloads when applicable.
- **Bugs & Failures Tab:** Clearly separates **Confirmed Bugs** (with severity, classification, description, expected/actual behavior, related test case, and failure reason) from **Suspected Failures / Triage Needed**.
- **Evidence Tab:** Authorized `<video controls>` playback, step & final screenshot gallery with clickable **Lightbox Preview Modal**, Playwright Trace `.zip` download, redacted Browser Console Logs & Network Errors, and redacted API Request/Response JSON viewer.

---

## 2. Verification Results

### Automated Frontend Tests & Build
- `npx vitest run src/pages/ExecutionReportsPage.test.tsx src/pages/ReportsPage.test.tsx`: **`2 passed (2)`**
- `npm run build` (`tsc -b && vite build`): **succeeded** (`built in 3.46s`)

### Live End-to-End Browser Verification (`http://127.0.0.1:5173/execution-reports`)
Executed a real multi-step Playwright run (1 passing checkout form test + 1 failing console-error test at `1920×1080`) against MySQL (`web_tester`) and FastAPI (`127.0.0.1:8000`), then verified in headless Chromium:
- **Reports Listing:** Loaded `Execution Reports` table (`1` row) and opened `Execution Report #1 — UI Browser Verify Project`.
- **Overview & Chart:** Verified `Test result distribution chart` and `Pass rate: 50%`.
- **Test Results & Details:** Verified `2` rows in table and opened Test Case Details panel.
- **Bugs & Failures:** Verified `Confirmed Bugs (1)` rendered separately from suspected failures.
- **Evidence Viewer:** Verified `<video>` playback (`readyState: 4`, `1920×1080`, `6.12s`), `4` screenshots, and screenshot lightbox modal open/close.
- **Exports:** Verified browser downloads `execution_1_report.pdf` and `execution_1_report.csv`.
- **Responsive & Console:** Verified `0` mobile horizontal overflow at `375×812`, `0` HTTP `>=400` errors, and `0` browser console errors.

---

## 3. Remaining Limitations
- **Per-step pass/fail timestamps:** Individual step timings/statuses inside `test_steps` are inferred from overall test execution status because `TestResult` currently stores a single test-level outcome and step screenshots rather than a per-step status array.
- **Client-side pagination:** `ExecutionReportsPage` fetches project report lists from `GET /api/v1/projects/{project_id}/execution-reports` and paginates in the browser (10 per page); very large workspaces with hundreds of runs per project may benefit from server-side `limit`/`offset` pagination later.
- **Local dev auth mode:** When no `X-User-Email` / Bearer token is supplied in local dev, `get_current_user` defaults to `admin@webtester.local`. Non-admin users without project ownership are enforced with `403 Forbidden`.
