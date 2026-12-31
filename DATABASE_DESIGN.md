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
    PROJECTS ||--o{ SEO_REPORTS : has
    PROJECTS ||--o{ CODE_ANALYSES : has
    USERS ||--o{ CHAT_SESSIONS : starts
    PROJECTS ||--o{ CHAT_SESSIONS : has
    CHAT_SESSIONS ||--o{ CHAT_MESSAGES : contains
    PROJECTS ||--o{ TEST_SCHEDULES : has
    PROJECTS ||--o{ PROJECT_DOCUMENTS : has
    PROJECTS ||--o{ PROJECT_MEMBERS : "shared with"
    USERS ||--o{ PROJECT_MEMBERS : "member of"
    PROJECTS ||--o{ CI_KEYS : has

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
- `signup_email` (`VARCHAR(254)`, NULLABLE): test inbox for automatic sign-up; NULL means never sign up
- `extra_instructions` (`TEXT`, NULL), `login_once_per_run` (`BOOLEAN`, DEFAULT `1`), `device` (`VARCHAR(20)`, DEFAULT `'full_hd'`), `environment_name` (`VARCHAR(60)`, DEFAULT `'default'`), `test_file_notes` (`JSON`, NULL: file name → note). Migration `f3a7d20b5c86`.
- `ai_model` (`VARCHAR(150)`, NULL): the AI model of the project as `provider:model`; NULL is automatic. Migration `a8c4e1f72b69`.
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

### 3.4 `crawl_batches` and `discovered_pages`
`crawl_batches` has one row per website crawl:
- `id` (PK, AI)
- `project_id` (FK → `projects.id`, ON DELETE CASCADE)
- `start_url`
- `page_count` (`INT`)
- `created_at`

`discovered_pages` stores routes and DOM structures discovered by the Frontend Discovery Engine. Pages of earlier batches are kept.
- `id` (`BIGINT UNSIGNED`, PK, AI)
- `project_id` (`BIGINT UNSIGNED`, FK → `projects.id`, ON DELETE CASCADE)
- `crawl_batch_id` (FK → `crawl_batches.id`, ON DELETE CASCADE, NULL)
- `category` (`VARCHAR(40)`, DEFAULT `'other'`, NOT NULL): set by `services/page_classifier.py`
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
Stores AI-generated and user-edited test cases. New ones are saved as `approved` with an empty `approved_by`; `structured_definition` of a frontend test also holds `script` and `script_by` (API_DESIGN.md 3.2).
- `crawl_batch_id` (FK → `crawl_batches.id`, ON DELETE SET NULL, NULL): the crawl a frontend test was generated from
- `generation_job_id` (FK → `background_jobs.id`, ON DELETE SET NULL, NULL): the generation job (test batch) that wrote the test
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

> **Approval of changes**: a `PATCH` that changes a test increments `version`, checks the new definition and saves it as `approved` with the user and time. `pending` and `invalidated` remain only in rows from before tests were approved by themselves; starting such a test approves it.

### 3.7 `test_runs`
Tracks execution jobs dispatched to Celery workers.
- `id` (`BIGINT UNSIGNED`, PK, AI)
- `project_id` (`BIGINT UNSIGNED`, FK → `projects.id`, ON DELETE CASCADE)
- `module_type` (`ENUM('frontend', 'backend', 'combined')`, NOT NULL)
- `auth_profile_id` (`BIGINT UNSIGNED`, FK → `auth_profiles.id`, NULL)
- `browser` (`ENUM('chromium', 'firefox', 'webkit')`, NULL)
- `viewport_width` (`INT`, NULL)
- `viewport_height` (`INT`, NULL)
- `environment_name` (`VARCHAR(60)`, NULL): the environment it was started on; NULL for runs before migration `f3a7d20b5c86`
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

### 3.12 `seo_reports`
One row per finished SEO check (migration `e4b7d920a6c1`, which also adds `seo_check` to `background_jobs.job_type`).
- `id` (`BIGINT UNSIGNED`, PK, AI)
- `project_id` (FK → `projects.id`, ON DELETE CASCADE, NOT NULL)
- `crawl_batch_id` (FK → `crawl_batches.id`, ON DELETE CASCADE, NULL): the crawl whose pages were checked; NULL for pages saved before batches existed
- `score` (`INT`, 0 to 100), `pages_checked` (`INT`)
- `high_count`, `medium_count`, `low_count` (`INT`): kinds of problems, not pages
- `results` (`JSON`): `problems`, `pages`, `notes` and `suggestions` as in `schemas/seo.py`. Sensitive values in addresses are removed before saving.
- `created_at` (`DATETIME(6)`, NOT NULL)

### 3.13 `code_analyses`
One row per finished code analysis (migration `b2f4c6a81d53`, which also adds `code_analysis` to `background_jobs.job_type` and `codebase` to `discovered_endpoints.source`).
- `id` (`BIGINT UNSIGNED`, PK, AI)
- `project_id` (FK → `projects.id`, ON DELETE CASCADE, NOT NULL)
- `source_name` (`VARCHAR(200)`): name of the ZIP file, or the folder
- `ai_used` (`BOOLEAN`): the user allowed parts of this code to be sent to the AI
- `files_checked`, `endpoint_count`, `critical_count`, `high_count`, `medium_count`, `low_count` (`INT`)
- `results` (`JSON`): `languages`, `frameworks`, `findings`, `routes` and `notes`, without secrets
- `created_at` (`DATETIME(6)`, NOT NULL)

The code itself is not in the database: `storage/code/<project_id>/analysis-<id>.zip` holds it with masked secrets, for the newest 3 analyses. `bug_reports.details_json.suggested_fix` holds the suggested fix.

### 3.14 `chat_sessions` and `chat_messages`
Conversations (migration `c4d8e1b7f290`).
- `chat_sessions`: `id`, `user_id` (FK → `users.id`, CASCADE), `project_id` (FK → `projects.id`, CASCADE, NULL until the project is created), `title` (`VARCHAR(150)`), `state` (`JSON`: step, draft, job, test and run ids), `documents` (`JSON`: name and text of requirement documents, passwords removed), timestamps
- `chat_messages`: `id`, `session_id` (FK → `chat_sessions.id`, CASCADE), `role` (`user`, `assistant`), `text`, `card` (`JSON`, NULL), `created_at`

### 3.15 `test_schedules`
Same migration. `id`, `project_id` (FK, CASCADE), `created_by` (FK → `users.id`, CASCADE), `name`, `frequency`, `hour`, `minute`, `weekday`, `day`, `timezone`, `is_active`, `next_run_at` (UTC, indexed), `last_run_at`, `last_run_ids` (`JSON`), `last_note`, timestamps.

The migration refuses to downgrade while conversations or schedules exist.

### 3.16 `project_documents` and `project_members`
Migration `d9a3f5c27e14`. It also moves the documents of conversations with a project to that project.
- `project_documents`: `id`, `project_id` (FK, CASCADE), `kind` (`requirement`, `brief`), `name` (`VARCHAR(120)`), `text` (`MEDIUMTEXT`, secrets masked), `is_cut` (only the first part was kept), `created_at`
- `project_members`: `id`, `project_id` (FK, CASCADE), `user_id` (FK → `users.id`, CASCADE), `created_at`; one row per project and user. The owner is not in it.

Files for upload tests are not in the database: `storage/test-files/<project_id>/`.

### 3.17 `ci_keys`
Migration `e6b1c93a7d42`.
- `id`, `project_id` (FK, CASCADE), `created_by` (FK → `users.id`, CASCADE), `name` (`VARCHAR(80)`), `key_hash` (`VARCHAR(64)`, SHA-256, unique), `hint` (last 4 characters), `created_at`, `last_used_at`. The key itself is never stored.

### 3.18 `project_environments`
Migration `f3a7d20b5c86`. The environments of a project that are not the default one; the default one is in `projects`.
- `id`, `project_id` (FK, CASCADE), `name` (`VARCHAR(60)`, unique in the project), `base_url`, `api_base_url`, `swagger_url`, `allowed_domains` (`JSON`), `environment_type`, `login_ids` (`JSON`: its `auth_profiles`, which are inactive meanwhile), `created_at`.
