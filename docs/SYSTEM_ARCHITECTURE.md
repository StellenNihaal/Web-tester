# WebTester AI — System Architecture (`docs/SYSTEM_ARCHITECTURE.md`)

## 1. High-Level Platform Architecture

WebTester AI is a multi-tier AI-powered QA automation platform built with **React + TypeScript + Vite**, **FastAPI**, **MySQL (SQLAlchemy + Alembic)**, **Redis + Celery**, **Playwright Python**, **Gemini LLM API**, and **Docker**.

```mermaid
flowchart TB
    User["QA / Admin User (Browser)"] --> ReactUI["React + Vite Dashboard (frontend/dashboard/src)"]
    ReactUI -->|"REST + Cookie Auth (/api/v1/*)"| FastAPI["FastAPI Backend (backend/app/main.py)"]

    FastAPI -->|"ORM / Transactions"| MySQL["MySQL 8.0 (web_tester)"]
    FastAPI -->|"Enqueue Tasks"| Redis["Redis Broker & Result Backend"]
    FastAPI -->|"Controlled LLM Prompts"| Gemini["Gemini API (test_generator.py)"]

    Redis --> CeleryWorker["Celery Workers (workers/jobs_worker.py, frontend_worker.py, backend_worker.py)"]
    CeleryWorker -->|"Read/Write State & Results"| MySQL
    CeleryWorker -->|"Frontend Crawl & Execution"| Playwright["Playwright Engine (app/automation/*)"]
    CeleryWorker -->|"API Execution"| HttpClient["Backend API Executor (api_executor.py)"]
    Playwright -->|"Screenshots, Videos, Traces"| Storage["Local / Volume Artifact Storage (STORAGE_DIR)"]
    FastAPI -->|"Authorized Streaming (/api/v1/evidence/{id})"| Storage
```

---

## 2. Core End-to-End Workflows

1. **Authentication & Project Setup**: `AuthContext.tsx` + `backend/app/api/auth.py` + `projects.py` + `authentication.py`.
2. **Discovery**:
   - Frontend Website Crawl: Website tab (`WebsitePanel.tsx`) -> `POST /api/v1/projects/{id}/jobs/crawl` -> `jobs_worker.execute_crawl_job_sync` -> `RouteDiscoveryService` -> `DiscoveredPage`.
   - Backend API Discovery: API tab (`ApiPanel.tsx`) -> `api_discovery.py` (OpenAPI, Postman, browser network) -> `DiscoveredEndpoint`.
3. **AI Test Generation & Approval**:
   - Agent, or `GenerateTests.tsx` -> `jobs/generate-frontend` or `jobs/generate-backend` -> `TestGeneratorService` + `test_validator.py` -> `TestCase` (`approved`).
   - Run in `ProjectTests.tsx` or the conversation -> `test_review.py` (`batch-approve` of the ticked tests) -> versioned `approved` / `rejected` state (`enforce_test_execution_policy`).
4. **Test Execution & Evidence**:
   - `ProjectTests.tsx` or `chat_agent.run_tests` -> `jobs/run-frontend` or `jobs/run-backend` -> `FrontendExecutor` / `ApiExecutor` -> `TestRun`, `TestResult`, `EvidenceArtifact`.
5. **Reporting & Bug Triage**:
   - `ProjectRuns.tsx`, `RunReport.tsx` & `BugList.tsx` -> `ReportGeneratorService` (`reports.py`) -> PDF/CSV/JSON exports & `BugReport` triage.
6. **SEO Testing**:
   - SEO Check tab (`SeoPanel.tsx`) -> `jobs/seo-check` -> `jobs_worker.execute_seo_check_job_sync` -> `SeoCheckService` (reads the public pages of a crawl batch) -> `seo_rules.evaluate` -> `SeoReport` -> PDF/Excel (`seo_export.py`).

---

## 3. Infrastructure & Deployment (`docker-compose.yml`)
- `mysql`: MySQL 8.0 with persistent `mysql_data` volume.
- `redis`: Redis 7-alpine broker (`internal_net`).
- `backend`: FastAPI Uvicorn service connected to `./storage:/storage`.
- `frontend-worker` & `backend-worker`: Celery worker containers sharing `./storage:/storage` and `internal_net`.
