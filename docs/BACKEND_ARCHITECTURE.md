# Backend Architecture (`docs/BACKEND_ARCHITECTURE.md`)

## 1. Layered FastAPI Architecture (`backend/app/`)

```mermaid
flowchart TD
    APIRoutes["API Routers (app/api/*.py)"] --> Security["Security Layer (app/security/*)"]
    APIRoutes --> Schemas["Pydantic Schemas (app/schemas/*.py)"]
    APIRoutes --> Services["Domain Services (app/services/*.py)"]
    APIRoutes --> Workers["Celery Workers (app/workers/*.py)"]

    Workers --> Services
    Workers --> Automation["Playwright & API Automation (app/automation/*)"]
    Services --> Models["SQLAlchemy Models (app/models/*.py)"]
    Automation --> Models
    Models --> MySQL["MySQL (app/database/session.py)"]
```

---

## 2. Directory Responsibilities
- **`app/api/`**: HTTP route handlers (`auth.py`, `projects.py`, `authentication.py`, `frontend_tests.py`, `backend_tests.py`, `test_cases.py`, `runs.py`, `reports.py`, `jobs.py`).
- **`app/schemas/`**: Request/response validation (`project.py`, `discovery.py`, `api_discovery.py`, `test_generation.py`, `test_review.py`, `execution.py`, `reporting.py`, `job.py`, `common.py`).
- **`app/services/`**: Business logic (`route_discovery.py`, `website_analyzer.py`, `api_discovery.py`, `prompt_templates.py`, `test_generator.py`, `test_validator.py`, `test_review.py`, `report_generator.py`).
- **`app/automation/`**: Execution & telemetry (`browser_engine.py`, `playwright_services.py`, `frontend_executor.py`, `api_executor.py`, `auth_manager.py`, `evidence_collector.py`, `telemetry.py`).
- **`app/workers/`**: Celery configuration and async job tasks (`celery_app.py`, `jobs_worker.py`, `frontend_worker.py`, `backend_worker.py`).
- **`app/security/`**: `access_control.py`, `credential_vault.py`, `execution_policy.py`, `target_validation.py`.
- **`app/database/`**: `base.py`, `session.py`, and Alembic migrations (`migrations/versions/`).
