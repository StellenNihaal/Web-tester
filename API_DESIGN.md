# Backend API Design — FastAPI REST Specification

## 1. Conventions

- **Base Prefix**: `/api/v1`
- **Content Type**: `application/json` (except `multipart/form-data` for Postman/OpenAPI file uploads and binary streaming for evidence artifacts)
- **Validation**: All request and response bodies are validated with Pydantic v2 schemas.
- **Standard Error Envelope**:
  ```json
  {
    "error": {
      "code": "VALIDATION_ERROR",
      "message": "Human-readable description",
      "details": []
    }
  }
  ```
- **Secret Redaction**: No endpoint ever returns decrypted passwords, API keys, or bearer tokens.

---

## 2. Endpoint Groups

### 2.1 System & Health (`app/main.py`)
| Method | Path | Description |
|---|---|---|
| `GET` | `/` | Service banner |
| `GET` | `/health` | Liveness & DB/Redis connectivity status |

### 2.2 Projects (`app/api/projects.py`)
| Method | Path | Description |
|---|---|---|
| `POST` | `/api/v1/projects` | Create project (validates `base_url`, `api_base_url`, `allowed_domains` & SSRF rules) |
| `GET` | `/api/v1/projects` | List projects accessible to current user |
| `GET` | `/api/v1/projects/{project_id}` | Get project details & summary counts |
| `PATCH` | `/api/v1/projects/{project_id}` | Update project URLs, allowed domains, environment type (see target configuration rules below) |
| `DELETE` | `/api/v1/projects/{project_id}` | Delete project and cascade artifacts |
| `POST` | `/api/v1/projects/{project_id}/verify-target` | Verify ownership/authorization of target domain |

**Target configuration rules**

- `base_url` and non-null `api_base_url` must pass SSRF validation and belong to `allowed_domains`. If `allowed_domains` is omitted on create, it defaults to the `base_url` host only.
- `allowed_domains` entries are plain hostnames or IP literals and also authorize their subdomains. Schemes, ports, paths, wildcards, bare TLDs (`com`) and shared suffixes (`co.uk`, `github.io`) are rejected with `400 TARGET_VALIDATION_ERROR`.
- An effective change to any of the three fields sets `target_verified` to `false` and clears the stored verification token. Differences in host case, default port, root slash, or domain order are not effective changes.
- When `allowed_domains` changes, the stored URLs are revalidated against the new list.
- In `PATCH`, `api_base_url: null` clears the value; omitting it keeps the stored value.
- `target_verified` and `verification_token` are ignored if sent by a client.

### 2.3 Authentication Profiles (`app/api/authentication.py`)
| Method | Path | Description |
|---|---|---|
| `POST` | `/api/v1/projects/{project_id}/auth-profiles` | Create encrypted frontend or backend auth profile |
| `GET` | `/api/v1/projects/{project_id}/auth-profiles` | List auth profiles (secrets masked) |
| `PATCH` | `/api/v1/projects/{project_id}/auth-profiles/{profile_id}` | Update auth profile & re-encrypt credentials |
| `DELETE` | `/api/v1/projects/{project_id}/auth-profiles/{profile_id}` | Delete auth profile & associated storage state |
| `POST` | `/api/v1/projects/{project_id}/auth-profiles/{profile_id}/test` | Validate auth profile against target login/endpoint |

### 2.4 Frontend Discovery & Testing (`app/api/frontend_tests.py`)
| Method | Path | Description |
|---|---|---|
| `POST` | `/api/v1/projects/{project_id}/frontend/discover` | Queue Playwright site exploration & DOM discovery job |
| `GET` | `/api/v1/projects/{project_id}/frontend/pages` | List discovered routes, forms, and interactive elements |
| `POST` | `/api/v1/projects/{project_id}/frontend/generate-tests` | Generate structured JSON frontend test cases via AI |
| `POST` | `/api/v1/projects/{project_id}/frontend/runs` | Queue execution of approved frontend tests |
| `GET` | `/api/v1/projects/{project_id}/frontend/runs` | List frontend test runs |

### 2.5 Backend/API Discovery & Testing (`app/api/backend_tests.py`)
| Method | Path | Description |
|---|---|---|
| `POST` | `/api/v1/projects/{project_id}/backend/discover/openapi` | Import & parse Swagger/OpenAPI URL or JSON/YAML file |
| `POST` | `/api/v1/projects/{project_id}/backend/discover/postman` | Import Postman collection JSON |
| `POST` | `/api/v1/projects/{project_id}/backend/discover/endpoints` | Manually add endpoint definitions |
| `GET` | `/api/v1/projects/{project_id}/backend/endpoints` | List discovered endpoints (filterable by method/source) |
| `POST` | `/api/v1/projects/{project_id}/backend/generate-tests` | Generate structured JSON API test cases via AI |
| `POST` | `/api/v1/projects/{project_id}/backend/runs` | Queue execution of approved backend API tests |
| `GET` | `/api/v1/projects/{project_id}/backend/runs` | List backend test runs |

### 2.6 Test Case Review & Approval (`app/api/frontend_tests.py` / `backend_tests.py` or shared router)
| Method | Path | Description |
|---|---|---|
| `GET` | `/api/v1/projects/{project_id}/test-cases` | List test cases (filter by `module_type`, `approval_status`, `severity`) |
| `GET` | `/api/v1/test-cases/{test_case_id}` | Get full structured test case definition |
| `PATCH` | `/api/v1/test-cases/{test_case_id}` | Edit test case (auto-invalidates prior approval if modified) |
| `POST` | `/api/v1/test-cases/{test_case_id}/approve` | Approve a single validated test case |
| `POST` | `/api/v1/test-cases/{test_case_id}/reject` | Reject a test case with optional reason |
| `POST` | `/api/v1/projects/{project_id}/test-cases/batch-approve` | Batch-approve a list of test case IDs |

### 2.7 Execution Monitoring (`app/api/frontend_tests.py`, `app/api/backend_tests.py`)
| Method | Path | Description |
|---|---|---|
| `GET` | `/api/v1/runs/{run_id}` | Get run status, progress counts, and timing |
| `GET` | `/api/v1/runs/{run_id}/results` | Get per-test results for a run |
| `POST` | `/api/v1/runs/{run_id}/cancel` | Request cancellation of an active Celery run |

### 2.8 Reports & Evidence (`app/api/reports.py`)
| Method | Path | Description |
|---|---|---|
| `POST` | `/api/v1/runs/{run_id}/report` | Generate/sync and return full execution report |
| `GET` | `/api/v1/runs/{run_id}/report` | Retrieve detailed execution report by execution ID |
| `GET` | `/api/v1/projects/{project_id}/execution-reports` | List execution reports for a project (filterable by date, status, type) |
| `GET` | `/api/v1/runs/{run_id}/report/results` | Retrieve individual test case results for an execution |
| `GET` | `/api/v1/runs/{run_id}/report/export` | Export execution report (`format=pdf|csv|json`) |
| `GET` | `/api/v1/projects/{project_id}/reports` | List bug reports for a project |
| `GET` | `/api/v1/reports/{report_id}` | Get full bug report with linked evidence metadata |
| `PATCH` | `/api/v1/reports/{report_id}` | Update bug report status (`open`, `acknowledged`, `resolved`) |
| `GET` | `/api/v1/projects/{project_id}/reports/export` | Export bug report summary (`format=pdf|xlsx|markdown|json`) |
| `GET` | `/api/v1/evidence/{artifact_id}` | Stream screenshot, video, or Playwright trace safely |

See [REPORT_GENERATION_API.md](docs/REPORT_GENERATION_API.md) for full execution report schemas, query parameters, redaction rules, and export details.

---

## 3. Sample Payloads

### 3.1 Start Frontend Run (`POST /api/v1/projects/{project_id}/frontend/runs`)
```json
{
  "test_case_ids": [101, 102, 105],
  "browser": "chromium",
  "viewport_width": 1280,
  "viewport_height": 720,
  "auth_profile_id": 4
}
```
- **Guard**: If any ID in `test_case_ids` has `approval_status != "approved"`, the API returns `409 Conflict` with the unapproved test IDs.

### 3.2 Structured AI Frontend Test Case (`structured_definition`)
```json
{
  "schema_version": "1.0",
  "start_url": "/login",
  "steps": [
    { "action": "fill", "selector": "input[name='email']", "value": "{{AUTH_USERNAME}}" },
    { "action": "fill", "selector": "input[name='password']", "value": "{{AUTH_PASSWORD}}" },
    { "action": "click", "selector": "button[type='submit']" },
    { "action": "assert_url", "expected_pattern": "/dashboard" },
    { "action": "assert_visible", "selector": "[data-testid='user-menu']" }
  ],
  "checks": {
    "fail_on_console_error": true,
    "fail_on_network_5xx": true
  }
}
```
