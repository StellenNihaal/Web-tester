# API Architecture (`docs/API_ARCHITECTURE.md`)

## 1. FastAPI Router Groups (`backend/app/api/`)

| Router Module | Prefix / Scope | Key Capabilities |
| :--- | :--- | :--- |
| `auth.py` | `/api/v1/auth` | `register`, `login` (PBKDF2 + HttpOnly `wt_session` cookie), `logout`, `me` |
| `projects.py` | `/api/v1/projects` | Project CRUD with `verify_project_access` & `audit_logs` |
| `authentication.py` | `/api/v1/projects/{project_id}/auth-profiles` | Encrypted frontend/backend auth profile CRUD & connection test |
| `frontend_tests.py` | `/api/v1/projects/{project_id}/frontend` | Legacy sync `discover`, `generate-tests`, `pages`, `runs` |
| `backend_tests.py` | `/api/v1/projects/{project_id}/backend` | OpenAPI/Postman/network discovery, `endpoints`, `generate-tests`, `runs` |
| `jobs.py` | `/api/v1/.../jobs` | Persistent background jobs (`crawl`, `generate-frontend`, `generate-backend`, `execute-frontend`, `execute-backend`, `active`, `result`, `cancel`) |
| `test_cases.py` | `/api/v1/.../test-cases` | Listing, detail, edit (version bump), `approve`, `reject`, `batch-approve` |
| `runs.py` | `/api/v1/.../runs` | Run details, results, cancel, combined frontend+backend runs |
| `reports.py` | `/api/v1/.../reports`, `/api/v1/runs/{run_id}/report`, `/api/v1/evidence/{id}` | Execution reports, PDF/CSV/JSON exports, bug triage, AI bug explain, authorized artifact streaming |

---

## 2. Audit Findings on API Layer
- **Missing Authorization on Legacy Endpoints**: `frontend_tests.py` (`discover_frontend_routes`, `list_discovered_pages`, `generate_frontend_tests`, `create_frontend_run`, `list_frontend_runs`) and `backend_tests.py` (`discover_endpoints`, `generate_backend_tests`, `create_backend_run`, etc.) do not consistently enforce `get_current_user` + `verify_project_access`, whereas `projects.py`, `jobs.py`, `test_cases.py`, `runs.py`, and `reports.py` do.
- **Synchronous vs. Async Overlap**: `frontend/discover` and `frontend/generate-tests` still execute synchronously in HTTP workers alongside `/jobs/crawl` and `/jobs/generate-frontend`.
