# Reporting & Evidence Architecture (`docs/REPORTING_ARCHITECTURE.md`)

## 1. Evidence & Report Generation Flow

Implemented in `backend/app/automation/evidence_collector.py`, `backend/app/services/report_generator.py`, `backend/app/api/reports.py`, and `frontend/dashboard/src/pages/ExecutionReportDetailPage.tsx`.

```mermaid
flowchart LR
    Run["TestRun + TestResult + EvidenceArtifact (MySQL + storage/)"] --> Gen["ReportGeneratorService (report_generator.py)"]
    Gen -->|"status == 'failed' ONLY"| Bugs["BugReport (possible bug; CONFIRMED_BUG only with proof)"]
    Gen -->|"status == 'error'"| Blocked["BLOCKED / INFRASTRUCTURE_ERROR (Never Confirmed Bug)"]
    Gen --> Timing["ExecutionTimingSchema (queue_wait_ms, overall_ms, sum_test_ms, overhead_ms)"]
    Gen --> API["GET /api/v1/runs/{id}/report & /export?format=pdf|csv|json"]
    API --> UI["ExecutionReportDetailPage.tsx (Donut Chart, Timeline, Failure Analysis, Evidence Viewer)"]
```

---

## 2. Classification & Accuracy Rules
- `generate_for_run` creates `BugReport`s **strictly** for `TestResult.status == "failed"`. Execution errors (`status == "error"` — navigation timeouts, hidden/missing/disabled/covered locators, browser crashes) are classified as `BLOCKED` or `INFRASTRUCTURE_ERROR` and never become confirmed bugs.
- `export_execution_report_pdf` (`services/run_report_pdf.py`) makes the PDF of a run on A4: the verdict with a bar of all results, what needs attention, each problem once (reason, expected and actual, suggested fix, steps, its last screenshot), a table of all tests, and times. The bug list and the SEO report use the same look and building blocks (`services/pdf_kit.py`). Screenshots are made smaller and only the top of a long page is shown; at most 40 are included. Steps never tell what was typed. The built-in PDF fonts have western letters only, so other alphabets are replaced by a short note.
- Authorized evidence streaming (`/api/v1/evidence/{artifact_id}`) enforces `verify_project_access` and `Path.resolve().relative_to(STORAGE_DIR)` path-traversal protection.
