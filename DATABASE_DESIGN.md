# Database Design — MySQL 8.0+ Schema

## 1. Overview

- **Primary Database**: MySQL 8.0+ (InnoDB engine, `utf8mb4` / `utf8mb4_unicode_ci`)
- **ORM & Migrations**: SQLAlchemy 2.x + Alembic (`backend/app/database/`)
- **Design Principles**:
  - Foreign keys enforce referential integrity with `ON DELETE CASCADE` where child records belong strictly to a parent project/run.
  - Sensitive credentials are stored only as encrypted ciphertext (`VARBINARY` / `TEXT`) in `auth_profiles`.
  - Structured test steps, assertions, and discovery metadata use MySQL `JSON` columns validated at the application layer via Pydantic.

---

## 2. Entity-Relationship Diagram

```mermaid
erDiagram
    USERS ||--o{ PROJECTS : owns
    PROJECTS ||--o{ AUTH_PROFILES : has
    PROJECTS ||--o{ DISCOVERED_PAGES : contains
    PROJECTS ||--o{ DISCOVERED_ENDPOINTS : contains
    PROJECTS ||--o{ TEST_CASES : has
    PROJECTS ||--o{ TEST_RUNS : executes
    PROJECTS ||--o{ BUG_REPORTS : tracks
    PROJECTS ||--o{ AUDIT_LOGS : records

    AUTH_PROFILES ||--o{ TEST_RUNS : used_in
    TEST_RUNS ||--o{ TEST_RESULTS : produces
    TEST_CASES ||--o{ TEST_RESULTS : evaluated_by
    TEST_RESULTS ||--o{ EVIDENCE_ARTIFACTS : attaches
    TEST_RESULTS ||--o| BUG_REPORTS : generates
```

---

## 3. Table Definitions

### 3.1 `users`
Supports project-level access control and audit attribution.
- `id` (`BIGINT UNSIGNED`, PK, AI)
- `email` (`VARCHAR(255)`, UNIQUE, NOT NULL)
- `hashed_password` (`VARCHAR(255)`, NOT NULL)
- `full_name` (`VARCHAR(150)`, NULL)
- `role` (`ENUM('admin', 'tester', 'viewer')`, DEFAULT `'tester'`)
- `is_active` (`BOOLEAN`, DEFAULT `TRUE`)
- `created_at` (`DATETIME(6)`, NOT NULL)
- `updated_at` (`DATETIME(6)`, NOT NULL)

### 3.2 `projects`
Represents a target website/application under test.
- `id` (`BIGINT UNSIGNED`, PK, AI)
- `owner_id` (`BIGINT UNSIGNED`, FK → `users.id`, NOT NULL)
- `name` (`VARCHAR(150)`, NOT NULL)
- `base_url` (`VARCHAR(512)`, NOT NULL)
- `api_base_url` (`VARCHAR(512)`, NULL)
- `swagger_url` (`VARCHAR(512)`, NULL)
- `allowed_domains` (`JSON`, NOT NULL) — list of authorized hostnames
- `environment_type` (`ENUM('staging', 'qa', 'sandbox', 'production')`, DEFAULT `'staging'`)
- `target_verified` (`BOOLEAN`, DEFAULT `FALSE`)
- `verification_token` (`VARCHAR(128)`, NULL)
- `created_at` (`DATETIME(6)`, NOT NULL)
- `updated_at` (`DATETIME(6)`, NOT NULL)

### 3.3 `auth_profiles`
Separates frontend and backend authentication configurations; stores encrypted secrets.
- `id` (`BIGINT UNSIGNED`, PK, AI)
- `project_id` (`BIGINT UNSIGNED`, FK → `projects.id`, ON DELETE CASCADE)
- `name` (`VARCHAR(120)`, NOT NULL)
- `module_type` (`ENUM('frontend', 'backend')`, NOT NULL)
- `auth_type` (`ENUM('form_login', 'bearer', 'basic', 'api_key', 'oauth2', 'cookie', 'custom_headers')`, NOT NULL)
- `login_url` (`VARCHAR(512)`, NULL)
- `instructions` (`TEXT`, NULL)
- `encrypted_credentials` (`TEXT`, NOT NULL) — AES-GCM / Fernet ciphertext; never plaintext
- `storage_state_path` (`VARCHAR(512)`, NULL) — protected path to Playwright storage state
- `is_active` (`BOOLEAN`, DEFAULT `TRUE`)
- `created_at` (`DATETIME(6)`, NOT NULL)
- `updated_at` (`DATETIME(6)`, NOT NULL)

### 3.4 `discovered_pages`
Stores routes and DOM structures discovered by the Frontend Discovery Engine.
- `id` (`BIGINT UNSIGNED`, PK, AI)
- `project_id` (`BIGINT UNSIGNED`, FK → `projects.id`, ON DELETE CASCADE)
- `url` (`VARCHAR(1024)`, NOT NULL)
- `route_path` (`VARCHAR(512)`, NOT NULL)
- `title` (`VARCHAR(255)`, NULL)
- `requires_auth` (`BOOLEAN`, DEFAULT `FALSE`)
- `http_status` (`INT`, NULL)
- `interactive_elements` (`JSON`, NOT NULL) — buttons, links, inputs, forms summary
- `navigation_links` (`JSON`, NOT NULL)
- `discovered_at` (`DATETIME(6)`, NOT NULL)
- **Indexes**: `(project_id, route_path(255))`

### 3.5 `discovered_endpoints`
Stores API endpoints from OpenAPI, browser network capture, Postman, or manual import.
- `id` (`BIGINT UNSIGNED`, PK, AI)
- `project_id` (`BIGINT UNSIGNED`, FK → `projects.id`, ON DELETE CASCADE)
- `source` (`ENUM('openapi', 'browser_network', 'postman', 'manual')`, NOT NULL)
- `method` (`ENUM('GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS', 'HEAD')`, NOT NULL)
- `path` (`VARCHAR(512)`, NOT NULL)
- `full_url` (`VARCHAR(1024)`, NOT NULL)
- `summary` (`VARCHAR(255)`, NULL)
- `auth_required` (`BOOLEAN`, DEFAULT `FALSE`)
- `is_destructive` (`BOOLEAN`, DEFAULT `FALSE`)
- `request_schema` (`JSON`, NULL)
- `response_schema` (`JSON`, NULL)
- `headers_template` (`JSON`, NULL)
- `discovered_at` (`DATETIME(6)`, NOT NULL)
- **Indexes**: `(project_id, method, path(255))`

### 3.6 `test_cases`
Stores AI-generated and user-edited test cases with strict approval tracking.
- `id` (`BIGINT UNSIGNED`, PK, AI)
- `project_id` (`BIGINT UNSIGNED`, FK → `projects.id`, ON DELETE CASCADE)
- `module_type` (`ENUM('frontend', 'backend')`, NOT NULL)
- `title` (`VARCHAR(255)`, NOT NULL)
- `description` (`TEXT`, NOT NULL)
- `category` (`VARCHAR(80)`, NOT NULL) — e.g., `navigation`, `form_validation`, `auth`, `schema`, `negative`, `security`
- `severity` (`ENUM('critical', 'high', 'medium', 'low')`, DEFAULT `'medium'`)
- `target_identifier` (`VARCHAR(512)`, NOT NULL) — route URL or `METHOD /endpoint`
- `is_destructive` (`BOOLEAN`, DEFAULT `FALSE`)
- `structured_definition` (`JSON`, NOT NULL) — validated Pydantic test schema (steps/request + assertions)
- `expected_result` (`TEXT`, NOT NULL)
- `approval_status` (`ENUM('pending', 'approved', 'rejected', 'invalidated')`, DEFAULT `'pending'`, NOT NULL)
- `version` (`INT UNSIGNED`, DEFAULT `1`, NOT NULL)
- `approved_by` (`BIGINT UNSIGNED`, FK → `users.id`, NULL)
- `approved_at` (`DATETIME(6)`, NULL)
- `rejection_reason` (`TEXT`, NULL)
- `created_by_ai` (`BOOLEAN`, DEFAULT `TRUE`)
- `created_at` (`DATETIME(6)`, NOT NULL)
- `updated_at` (`DATETIME(6)`, NOT NULL)
- **Indexes**: `(project_id, module_type, approval_status)`

> **Approval Invalidation Rule**: Any `PATCH` to `structured_definition`, `expected_result`, `target_identifier`, or `is_destructive` when `approval_status == 'approved'` increments `version`, sets `approval_status = 'invalidated'`, and clears `approved_by` / `approved_at`.

### 3.7 `test_runs`
Tracks execution jobs dispatched to Celery workers.
- `id` (`BIGINT UNSIGNED`, PK, AI)
- `project_id` (`BIGINT UNSIGNED`, FK → `projects.id`, ON DELETE CASCADE)
- `module_type` (`ENUM('frontend', 'backend', 'combined')`, NOT NULL)
- `auth_profile_id` (`BIGINT UNSIGNED`, FK → `auth_profiles.id`, NULL)
- `browser` (`ENUM('chromium', 'firefox', 'webkit')`, NULL)
- `viewport_width` (`INT`, NULL)
- `viewport_height` (`INT`, NULL)
- `status` (`ENUM('queued', 'running', 'completed', 'failed', 'cancelled')`, DEFAULT `'queued'`, NOT NULL)
- `celery_task_id` (`VARCHAR(128)`, NULL)
- `total_tests` (`INT`, DEFAULT `0`)
- `passed_tests` (`INT`, DEFAULT `0`)
- `failed_tests` (`INT`, DEFAULT `0`)
- `error_tests` (`INT`, DEFAULT `0`)
- `started_at` (`DATETIME(6)`, NULL)
- `finished_at` (`DATETIME(6)`, NULL)
- `created_by` (`BIGINT UNSIGNED`, FK → `users.id`, NOT NULL)
- `created_at` (`DATETIME(6)`, NOT NULL)

### 3.8 `test_results`
Per-test outcome within a `test_run`.
- `id` (`BIGINT UNSIGNED`, PK, AI)
- `test_run_id` (`BIGINT UNSIGNED`, FK → `test_runs.id`, ON DELETE CASCADE)
- `test_case_id` (`BIGINT UNSIGNED`, FK → `test_cases.id`, ON DELETE CASCADE)
- `status` (`ENUM('passed', 'failed', 'error', 'skipped')`, NOT NULL)
- `duration_ms` (`INT`, NULL)
- `actual_result` (`TEXT`, NULL)
- `error_description` (`TEXT`, NULL)
- `http_status_code` (`INT`, NULL)
- `response_time_ms` (`INT`, NULL)
- `console_errors` (`JSON`, NULL)
- `network_errors` (`JSON`, NULL)
- `redacted_request` (`JSON`, NULL)
- `response_snapshot` (`JSON`, NULL)
- `executed_at` (`DATETIME(6)`, NOT NULL)

### 3.9 `evidence_artifacts`
References files stored in `storage/` (screenshots, videos, traces, logs).
- `id` (`BIGINT UNSIGNED`, PK, AI)
- `test_result_id` (`BIGINT UNSIGNED`, FK → `test_results.id`, ON DELETE CASCADE)
- `artifact_type` (`ENUM('screenshot', 'video', 'trace', 'log')`, NOT NULL)
- `file_path` (`VARCHAR(512)`, NOT NULL) — relative path inside `storage/`
- `mime_type` (`VARCHAR(100)`, NOT NULL)
- `size_bytes` (`BIGINT UNSIGNED`, NOT NULL)
- `created_at` (`DATETIME(6)`, NOT NULL)

### 3.10 `bug_reports`
Structured failure reports generated for failed tests.
- `id` (`BIGINT UNSIGNED`, PK, AI)
- `project_id` (`BIGINT UNSIGNED`, FK → `projects.id`, ON DELETE CASCADE)
- `test_result_id` (`BIGINT UNSIGNED`, FK → `test_results.id`, ON DELETE CASCADE, UNIQUE)
- `module_type` (`ENUM('frontend', 'backend')`, NOT NULL)
- `title` (`VARCHAR(255)`, NOT NULL)
- `severity` (`ENUM('critical', 'high', 'medium', 'low')`, NOT NULL)
- `route_or_endpoint` (`VARCHAR(512)`, NOT NULL)
- `expected_result` (`TEXT`, NOT NULL)
- `actual_result` (`TEXT`, NOT NULL)
- `details_json` (`JSON`, NOT NULL)
- `status` (`ENUM('open', 'acknowledged', 'resolved')`, DEFAULT `'open'`)
- `created_at` (`DATETIME(6)`, NOT NULL)

### 3.11 `audit_logs`
Security and compliance trail (without secrets).
- `id` (`BIGINT UNSIGNED`, PK, AI)
- `user_id` (`BIGINT UNSIGNED`, FK → `users.id`, NULL)
- `project_id` (`BIGINT UNSIGNED`, FK → `projects.id`, ON DELETE CASCADE, NULL)
- `action` (`VARCHAR(100)`, NOT NULL)
- `entity_type` (`VARCHAR(80)`, NOT NULL)
- `entity_id` (`BIGINT UNSIGNED`, NULL)
- `metadata_json` (`JSON`, NULL)
- `created_at` (`DATETIME(6)`, NOT NULL)
