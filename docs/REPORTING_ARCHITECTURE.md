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
- `export_execution_report_pdf` generates a multi-page ReportLab PDF with a styled header banner, 5-card statistics grid, distribution bar, separate timing breakdown, word-wrapped test details, failure analysis, and evidence references.
- Authorized evidence streaming (`/api/v1/evidence/{artifact_id}`) enforces `verify_project_access` and `Path.resolve().relative_to(STORAGE_DIR)` path-traversal protection.
