# Development Roadmap — Milestone-Wise Plan

## 1. Milestone Breakdown

### Milestone 1: Project Setup, FastAPI, React, MySQL, and Docker
- **Goal**: Establish the production-ready foundation across backend, frontend, MySQL, Redis/Celery wiring, and Docker Compose.
- **Deliverables**:
  - `backend/app/config.py` (Pydantic Settings), `backend/app/database/` (SQLAlchemy 2.x + Alembic initial migration for MySQL), `backend/app/models/`, `backend/app/schemas/`
  - Align `frontend/dashboard/` to **React + TypeScript + Vite** (`tsconfig.json`, `.tsx` components) and scaffold modular frontend directories
  - `backend/app/api/projects.py` (initial project CRUD)
  - `docker/backend.Dockerfile`, `docker/frontend.Dockerfile`, `docker/nginx.conf`, `docker-compose.yml` (MySQL 8, Redis 7, Backend, Frontend, Nginx)
  - Pytest setup in `backend/tests/` verifying `/health` and project CRUD against test DB
- **Completion Criteria**: Containers start cleanly; Alembic migrations apply to MySQL; `pytest` and `npm run build` pass.

### Milestone 2: Playwright Browser Manager & Website Discovery
- **Goal**: Crawl authorized target websites and extract routes, DOM elements, and navigation structure.
- **Deliverables**:
  - `backend/app/automation/browser_engine.py` (isolated Playwright browser/context lifecycle, browser & viewport selection)
  - `backend/app/services/website_analyzer.py` & `backend/app/services/route_discovery.py`
  - `backend/app/workers/frontend_worker.py` (Celery task for async discovery)
  - `POST /api/v1/projects/{id}/frontend/discover` & `GET .../frontend/pages`
  - Frontend UI in `frontend/frontend-testing/` to trigger discovery and inspect discovered pages
- **Completion Criteria**: Discovery crawls a local test site, persists `discovered_pages`, and passes unit/integration tests.

### Milestone 3: OpenAPI & Browser-Based API Discovery
- **Goal**: Discover and normalize backend API endpoints from OpenAPI, browser network logs, Postman collections, and manual entry.
- **Deliverables**:
  - `backend/app/services/api_discovery.py` (OpenAPI 3.x/Swagger 2.0 parser, Postman v2.1 parser, browser network request filter)
  - `backend/app/api/backend_tests.py` (discovery/import/list endpoints)
  - Frontend UI in `frontend/backend-testing/` for Swagger URL import, Postman upload, and manual endpoint creation
- **Completion Criteria**: Endpoints from all 4 sources persist cleanly to `discovered_endpoints` with tests verifying schema extraction.

### Milestone 4: Authentication Manager
- **Goal**: Securely store, decrypt, and apply separate Frontend and Backend authentication profiles.
- **Deliverables**:
  - `backend/app/security/credential_vault.py` (symmetric encryption at rest + secret redaction helpers)
  - `backend/app/automation/auth_manager.py` (Playwright form login + `storage_state` persistence; API Bearer/Basic/API-Key/OAuth2/Cookie/Custom header injection)
  - `backend/app/api/authentication.py` & UI in `frontend/authentication/`
- **Completion Criteria**: Credentials are encrypted in MySQL, never logged or returned in API responses, and verified via auth tests.

### Milestone 5: AI Test Generation & Structured JSON Schemas
- **Goal**: Generate schema-validated frontend and backend test cases from discovery data without arbitrary code execution.
- **Deliverables**:
  - `backend/app/schemas/` (strict Pydantic schemas for Frontend step-based tests and Backend HTTP tests)
  - `backend/app/services/test_generator.py` (LLM integration with structured JSON output, prompt sanitization excluding secrets)
  - `backend/app/services/test_validator.py` (Controlled Action Registry + schema validation)
- **Completion Criteria**: Invalid actions or code-like payloads are rejected; valid JSON test cases save as `approval_status='pending'`.

### Milestone 6: Test Case Review & Approval System
- **Goal**: Enable users to inspect, edit, approve, reject, and batch-approve test cases with automatic invalidation on edit.
- **Deliverables**:
  - Test case review/edit/approve/reject/batch-approve endpoints
  - Automatic approval invalidation when an approved test case is modified
  - Frontend UI in `frontend/test-cases/` with step editor, diff/version indicator, and batch controls
- **Completion Criteria**: Editing an approved test flips status to `invalidated`; unapproved tests cannot be queued for execution.

### Milestone 7: Frontend & Backend Execution Engines
- **Goal**: Execute only approved test cases independently using Playwright browser and `APIRequestContext`.
- **Deliverables**:
  - `backend/app/automation/frontend_executor.py` (executes validated UI steps, tracks console errors, network failures, layout checks)
  - `backend/app/automation/api_executor.py` (executes validated HTTP tests via `APIRequestContext`, checks status/schema/latency/security)
  - `backend/app/workers/frontend_worker.py` & `backend/app/workers/backend_worker.py`
  - Frontend UI in `frontend/execution/` showing live run progress and results
- **Completion Criteria**: Both engines run independently, enforce `approval_status == 'approved'`, and record `test_results`.

### Milestone 8: Evidence Collection & Bug Reporting
- **Goal**: Capture rich failure artifacts and generate structured bug reports.
- **Deliverables**:
  - `backend/app/automation/evidence_collector.py` (screenshots, videos, Playwright traces, redacted logs stored in `storage/`)
  - `backend/app/services/report_generator.py` & `backend/app/api/reports.py` (bug report creation, export, safe artifact streaming)
  - Frontend UI in `frontend/reports/` displaying screenshots, video playback, console/network errors, and export actions
- **Completion Criteria**: Failed tests automatically produce `evidence_artifacts` and `bug_reports` with redacted secrets.

### Milestone 9: Security Hardening, Regression Testing & Deployment
- **Goal**: Harden SSRF, rate limits, destructive operation guards, and finalize Docker + Nginx deployment.
- **Deliverables**:
  - `backend/app/security/target_validation.py` (DNS/IP check blocking private/loopback/link-local IPs, redirect validation, domain allowlist)
  - `backend/app/security/execution_policy.py` (timeouts, rate limits, destructive API guard)
  - Full Pytest regression suite, Playwright E2E smoke tests, and production `docker-compose.yml` verification
- **Completion Criteria**: Security test suite passes (SSRF, secret redaction, unapproved test rejection, destructive guard); full stack runs via Docker Compose.

---

## 2. Technical Risks & Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| LLM outputs malformed JSON or unsupported actions | Execution failure or security risk | Enforce structured JSON mode + strict Pydantic validation + Controlled Action Registry; reject/retry on schema error |
| SSRF via user-supplied target URL or HTTP redirect | Internal network/cloud metadata exposure | Resolve DNS before every request, block RFC1918/loopback/link-local IPs, validate every redirect hop |
| Celery worker instability on Windows | Tasks hang or fail during local dev | Run Celery with `--pool=solo` on Windows local dev; use Linux containers in Docker for production |
| Flaky Playwright selectors on dynamic SPAs | False positive test failures | Prefer `data-testid`/role/text locators, explicit auto-waiting, and capture traces/screenshots on failure |
| Secret leakage into logs, AI prompts, or reports | Credential compromise | Central redaction filter in logging, placeholder tokens (`{{AUTH_USERNAME}}`) in AI prompts, masked API responses |
| Destructive API tests (`DELETE`/`PUT`) run on production | Data loss | Require `environment_type != 'production'` or explicit destructive-test confirmation + separate approval |

---

## 3. Windows Development Commands Reference

All commands below assume PowerShell in `c:\xampp\htdocs\Web tester`:

- **Start MySQL & Redis (via Docker Desktop)**:
  `docker compose up -d mysql redis`
  *Starts only the database and message broker containers so you can run FastAPI/Celery locally with hot reload.*
- **Run Alembic database migrations**:
  `cd backend; ..\.venv\Scripts\alembic.exe upgrade head`
  *Applies pending schema migrations to MySQL.*
- **Run FastAPI backend**:
  `cd backend; ..\.venv\Scripts\fastapi.exe dev app/main.py`
  *Starts the FastAPI dev server with auto-reload on `http://127.0.0.1:8000`.*
- **Run Celery worker on Windows**:
  `cd backend; ..\.venv\Scripts\celery.exe -A app.workers.celery_app worker --pool=solo -l info`
  *Starts the background worker; `--pool=solo` is required on Windows because `prefork` is not supported.*
- **Run React frontend**:
  `cd frontend\dashboard; npm run dev`
  *Starts the Vite dev server on `http://localhost:5173` with `/api` proxied to FastAPI.*
- **Run Backend tests**:
  `cd backend; ..\.venv\Scripts\pytest.exe -v`
  *Executes unit and integration tests.*
