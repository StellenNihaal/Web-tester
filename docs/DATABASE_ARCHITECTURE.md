# Database Architecture (`docs/DATABASE_ARCHITECTURE.md`)

## 1. MySQL Schema & Relationships (`backend/app/models/`)

Managed via SQLAlchemy 2.0 ORM (`app/database/session.py`) and Alembic (`app/database/migrations/versions/`).

```mermaid
erDiagram
    users ||--o{ projects : owns
    users ||--o{ background_jobs : triggers
    projects ||--o{ auth_profiles : configures
    projects ||--o{ discovered_pages : discovers
    projects ||--o{ discovered_endpoints : discovers
    projects ||--o{ test_cases : contains
    projects ||--o{ test_runs : executes
    projects ||--o{ bug_reports : tracks
    projects ||--o{ background_jobs : scopes
    test_runs ||--o{ test_results : produces
    test_cases ||--o{ test_results : evaluated_in
    test_results ||--o{ evidence_artifacts : attaches
    test_results ||--o| bug_reports : generates
```

---

## 2. Core Tables
- `users` (`user.py`), `projects` (`project.py`), `auth_profiles` (`auth_profile.py`)
- `discovered_pages` & `discovered_endpoints` (`discovery.py`)
- `test_cases` (`test_case.py`) — versioned with `approval_status`, `version`, `approved_by`, `approved_at`
- `test_runs` & `test_results` (`execution.py`) — stores `console_errors`, `network_errors`, `redacted_request`, `response_snapshot`
- `evidence_artifacts` (`reporting.py`), `bug_reports` (`reporting.py`), `audit_logs` (`reporting.py`)
- `background_jobs` (`job.py`) — `status`, `progress_percent`, `current_step`, `idempotency_key`, `result_reference`
- `seo_reports` (`seo.py`) — `score`, problem counts, `results` of one SEO check of a crawl batch
