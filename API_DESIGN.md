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

**Signing in**: every `/api/v1` address except `auth/register`, `auth/login` and `auth/logout` needs the `wt_session` cookie that a login sets. Without it the answer is 401, in every `APP_ENV`. An `X-User-Email` header is ignored. With `SIGNUP_OPEN=false`, `auth/register` answers 403 and creates no account.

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
- `signup_email` (optional) is the project's test inbox. `null` or an empty string turns automatic sign-up off.
- `auto_run_new_tests` (default `false`, set with `PATCH`): when a frontend or backend generation job finishes, up to 20 of its new tests that are critical or high, or change data, are approved and queued as one run (`services/auto_run.py`): most severe first, data-changing first at the same severity, with `confirm_destructive` set by the switch. On a `production` project data-changing tests never run. Medium and low tests wait for a click. The generation job's `result_reference.auto_run` holds `{job_id, run_id, test_count, waiting_for_click, changes_data}`, or `{error}`. Switching it is audit-logged as `project.auto_run_new_tests`.

### 2.3 Authentication Profiles (`app/api/authentication.py`)
| Method | Path | Description |
|---|---|---|
| `POST` | `/api/v1/projects/{project_id}/auth-profiles` | Create encrypted frontend or backend auth profile |
| `GET` | `/api/v1/projects/{project_id}/auth-profiles` | List auth profiles (secrets masked) |
| `PATCH` | `/api/v1/projects/{project_id}/auth-profiles/{profile_id}` | Update auth profile & re-encrypt credentials |
| `DELETE` | `/api/v1/projects/{project_id}/auth-profiles/{profile_id}` | Delete auth profile & associated storage state |
| `POST` | `/api/v1/projects/{project_id}/auth-profiles/{profile_id}/test` | Validate auth profile against target login/endpoint. Login fields are found on the page when the saved selectors do not match it; a refusal is returned in the site's own words, without the credentials |
| `POST` | `/api/v1/projects/{project_id}/auth-profiles/{profile_id}/manual-login` | Open a visible browser window on the API's computer where a person logs in (CAPTCHA, one-time code); answers within about 4 minutes, when the window is closed. Frontend logins only; 409 when `APP_ENV=production` |

### 2.4 Frontend Discovery & Testing (`app/api/frontend_tests.py`)
| Method | Path | Description |
|---|---|---|
| `POST` | `/api/v1/projects/{project_id}/frontend/discover` | Queue Playwright site exploration & DOM discovery job |
| `GET` | `/api/v1/projects/{project_id}/frontend/crawl-batches` | List crawl batches, newest first |
| `GET` | `/api/v1/projects/{project_id}/frontend/pages` | List discovered routes, forms, and interactive elements of one crawl batch (`?crawl_batch_id=`, default newest) |
| `POST` | `/api/v1/projects/{project_id}/frontend/generate-tests` | Generate structured JSON frontend test cases via AI |
| `POST` | `/api/v1/projects/{project_id}/frontend/runs` | Queue execution of approved frontend tests |
| `GET` | `/api/v1/projects/{project_id}/frontend/runs` | List frontend test runs. `test_batch_numbers` are the test batches the run's tests came from |

**Capturing APIs**: `POST /api/v1/projects/{project_id}/jobs/capture-apis` (`start_url`, `max_depth`, `max_pages`, `timeout_ms`) queues an `api_capture` job that opens the website's pages signed out and saves the API calls they make as `browser_network` endpoints. `result_reference` is `{module_type, endpoints_discovered}`. A cancelled or failed capture keeps the endpoints of the one before.

**Signing in before a crawl** (`POST /api/v1/projects/{project_id}/jobs/discover`)

| Field | Default | Meaning |
|---|---|---|
| `auth_mode` | `none` | `auto` signs in first; `none` crawls public pages only |
| `auth_profile_id` | `null` | Login to use; implies `auto`. Without it, the newest active frontend login is used |
| `confirm_production_signup` | `false` | Allows this one crawl to create an account on a `production` project |
| `auto_limits` | `false` | Ignores `max_depth`, `max_pages` and `timeout_ms`: follows links until no new kind of page is left, with one example per kind of record and at most 8 public pages per folder. Stops at 300 pages (30 of them as a visitor when there is a login) or after 35 minutes (8 for the visitor part) |
| `generate_tests` | `false` | Queues a generation job afterwards (`result_reference.generation_job_id`). The tests stay `pending` |
| `check_seo` | `false` | Queues an SEO check of the found pages afterwards (`result_reference.seo_job_id`); `suggest_texts` is passed on to it (see 2.9) |

With `auto`, a saved login is always used first, and a failed login never leads to a sign-up. Without a saved login, the crawler creates one account if the site has a sign-up form and the project has a `signup_email`. The login is encrypted and saved as a normal authentication profile before the form is sent, so it is reused and no second account is made. The crawl then runs once signed out and once signed in, within `max_pages`. The signed-in part visits the area the login leads to (for example `/dashboard/...`) before other pages.

`result_reference.authentication` is `{status, message, auth_profile_id, signed_in_pages}`. `status` is one of `signed_in`, `signed_up`, `verification_required`, `login_failed`, `signup_failed`, `skipped`, `not_available`. With any status but the first two, the crawl continues with public pages.

`cover_all_pages: true` on `jobs/generate-frontend` generates tests for every discovered page in small groups and ignores `max_cases`. Login, sign-up with an existing address, and pages the AI left out get built-in tests.

`interactive_elements.access` of a page is `authenticated` only if a visitor without the login does not get the same page; the crawler checks this for every page it finds while signed in. `requires_auth` is also true for pages that merely contain a login form.

**Crawl batches**

Every crawl creates a batch and keeps the pages of earlier batches. Each page gets a `category` by fixed rules (no AI): `error`, `signed_in`, `authentication`, `home`, `pricing`, `contact`, `legal`, `resources`, `solutions`, `product`, `company` or `other`.

`GET .../frontend/crawl-batches` returns `[{id, number, start_url, page_count, test_case_count, page_categories, created_at}]`. `number` counts within the project, and `page_categories` maps each category to its number of pages. It is empty for old crawls whose pages were not kept.

`jobs/generate-frontend` accepts `crawl_batch_id` (default: the newest batch; 404 if it belongs to another project). Only pages of that batch are sent to the AI and accepted as targets, and the new tests carry the same `crawl_batch_id`. A finished crawl job has `result_reference.crawl_batch_id`, and `pages_left: true` if a limit stopped it before all links were visited. Test case `category` values are stored in snake_case.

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
| `GET` | `/api/v1/projects/{project_id}/test-batches` | List test batches of one module (`?module_type=frontend\|backend`), newest first: `[{id, number, crawl_batch_id, test_case_count, created_at}]`. A batch is the tests of one generation job; its `id` is the test cases' `generation_job_id` |
| `GET` | `/api/v1/test-cases/{test_case_id}` | Get full structured test case definition |
| `PATCH` | `/api/v1/test-cases/{test_case_id}` | Edit test case (auto-invalidates prior approval if modified) |
| `POST` | `/api/v1/test-cases/{test_case_id}/approve` | Approve a single validated test case |
| `POST` | `/api/v1/test-cases/{test_case_id}/reject` | Reject a test case with optional reason |
| `POST` | `/api/v1/projects/{project_id}/test-cases/batch-approve` | Batch-approve a list of test case IDs |

**Destructive tests**: a frontend test is marked `is_destructive` when the AI says so, or when fixed rules see it delete, pay, act at once (Next call, Approve, Archive, Send test SMS), send a filled-in form (not a test of input the site must refuse), or change the signed-in account's password or email. `structured_definition.destructive_reason` says why in plain words. A `PATCH` with only `is_destructive` is the user's own choice: it sets `destructive_set_by: "user"`, keeps the version and approval, and is audit-logged as `test_case.destructive_set`. Neither key can be changed through `structured_definition`.

### 2.7 Execution Monitoring (`app/api/frontend_tests.py`, `app/api/backend_tests.py`)
| Method | Path | Description |
|---|---|---|
| `GET` | `/api/v1/runs/{run_id}` | Get run status, progress counts, and timing |
| `GET` | `/api/v1/runs/{run_id}/results` | Get per-test results for a run. `test_title` names the test; `explanation` says in plain words why a frontend test did not pass or passed with warnings (`null` otherwise). Frontend results also carry `with_warnings`, `step_outcomes` and `step_notes` per step, and `review` (the AI: `goal_reached` yes/no/unsure, `reason`, `evidence`), `error_description` keeps the exact message |
| `GET` | `/api/v1/projects/{project_id}/{module_type}/batch-results` | One entry per test batch that was run (`frontend` or `backend`), newest first: how many of its tests were run, and passed / failed / blocked counted by the **newest result of each test**. `active_run_ids` lists its waiting or running runs. Number `0` holds tests that belong to no batch |
| `GET` | `/api/v1/projects/{project_id}/{module_type}/batch-results/{number}` | The newest result of each test of that batch (a test that ran again replaces its older result here; skipped tests of cancelled runs do not count), the runs those results come from, and `active_run_ids`. **404** for a batch that does not exist. Older results stay in their runs and reports |
| `POST` | `/api/v1/runs/{run_id}/cancel` | Cancel a queued or running run, and its background job if it has one |

**Background jobs** (`/api/v1/jobs/{job_id}`): status, progress and results are stored in MySQL; Redis only carries the message.

- A job's response has `test_case_ids`: for a `frontend_execution` or `backend_execution` job, the IDs of the tests it runs; empty for any other job. The Test Cases list uses it to show those tests as "Running" (or "Waiting to run" while queued) and to block Execute, ticking and "Run again" for them until the run ends.
- A job or run is started once. The worker takes it with an atomic `queued` -> `running` update, so a duplicate or redelivered message is skipped.
- Cancelling a job also cancels its run, and the other way round. The test that is running finishes; the remaining ones do not start. A cancelled run keeps its results and gets no bug reports.
- If Redis cannot be reached, the request that starts a job answers **503** and the job and run are stored as `failed`. The same request can be sent again.
- A job is marked `failed` after `STALE_JOB_TIMEOUT_S` (120 s) without a heartbeat (the worker died), or if it was stored but never published. This is checked when jobs are read or started. **An interrupted job is not resumed**: start it again. Its worker cannot complete it afterwards.
- Identical requests that arrive while a job is queued or running return that job.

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
| `GET` | `/api/v1/projects/{project_id}/reports/export` | Export bug report summary (`format=pdf|xlsx|markdown|json`, optional `module_type=frontend|backend`) |
| `GET` | `/api/v1/evidence/{artifact_id}` | Stream screenshot, video, or Playwright trace safely |

See [REPORT_GENERATION_API.md](docs/REPORT_GENERATION_API.md) for full execution report schemas, query parameters, redaction rules, and export details.

### 2.9 SEO Testing (`app/api/seo.py`, job in `app/api/jobs.py`)
| Method | Path | Description |
|---|---|---|
| `POST` | `/api/v1/projects/{project_id}/jobs/seo-check` | Queue an `seo_check` job: `crawl_batch_id` (default: newest crawl), `suggest_texts` (default `false`: AI adds better titles and descriptions) |
| `GET` | `/api/v1/projects/{project_id}/seo/reports` | The newest 50 reports, without their problems |
| `GET` | `/api/v1/seo/reports/{report_id}` | One report with `results` (`problems`, `pages`, `notes`, `suggestions`) |
| `GET` | `/api/v1/seo/reports/{report_id}/export?format=pdf\|xlsx` | Download |

`result_reference` of a finished job is `{module_type: "seo", seo_report_id, score}`. A cancelled check saves nothing.

- **Pages**: pages that need a login are skipped. Pages that refuse the visit (401, 403, 429), do not open in time, or lead to another website are not judged; `notes` says how many. A page that answers 404 or 5xx is a problem.
- **Links** are visited once each with `HEAD` (then `GET` if that fails), only inside `allowed_domains`, at most 500. Only 404, 410 and 5xx count as broken. Links that log out or delete are not opened.
- **Score**: every page starts at 100 and loses 30, 10 or 3 for each high, medium or low problem (0 if it does not open). The site gets the average, minus 30, 8 or 2 for each problem of `robots.txt` or the sitemap.
- **Test sites**: on every environment except `production`, hiding from Google (`noindex`, `robots.txt`) is a note, not a problem.
- **Load time** is the largest contentful paint on the worker's own connection. A slow page is measured twice and the faster value counts.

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
`session` (optional) is `anonymous` or `authenticated`: whether the browser starts signed in. If a run names no authentication profile, such cases use the project's own. An `authenticated` case without a working login is inconclusive, not failed.

Cases saved from functional scenarios use the same step fields alongside their original `target`, `input_data` and `assertions`. A case passes only if it has at least one assertion and every step succeeds; see `docs/PLAYWRIGHT_ACTION_ENGINE.md` section 2.1.

### 3.3 Structured Backend Test Case (`structured_definition`)
```json
{
  "request": {
    "method": "POST",
    "path": "/api/users/{id}/notes",
    "path_params": { "id": 42 },
    "query_params": { "notify": true },
    "headers": { "Authorization": "{{AUTH_HEADER}}" },
    "content_type": "application/json",
    "body": { "text": "Hello" }
  },
  "assertions": {
    "expected_status_codes": [201],
    "expected_content_type": "application/json",
    "expected_headers": { "Location": "/api/notes/*" },
    "required_json_keys": ["id"],
    "expected_json": { "text": "Hello" },
    "json_schema": { "type": "object", "properties": { "id": { "type": "integer" } } },
    "body_contains": [],
    "max_response_time_ms": 3000
  }
}
```
- **Sent exactly as saved.** There are no defaults: a missing method or path, an unfilled or unused path parameter, an unknown field, a redacted value or an unresolved `{{NAME}}` makes the case inconclusive (`status: error`, `error_code: test_definition_error`), and nothing is sent. Redirects are not followed.
- **Endpoint.** `path` is relative to `api_base_url` (or `base_url`). A full URL must have the same scheme, host and port as one of the two. Target and SSRF checks run on the final URL.
- **Passing.** Every assertion must succeed, and at least one must be about the response itself (not only its duration). If no status is expected, a response outside 2xx is inconclusive. `expected_json` allows extra object fields; `*` in an expected header matches any text. JSON schemas may not use external `$ref`s.
- **References.** A backend authentication profile is applied automatically and also provides `{{AUTH_HEADER}}`, `{{AUTH_BEARER_TOKEN}}`, `{{AUTH_USERNAME}}`, `{{AUTH_PASSWORD}}`, `{{AUTH_API_KEY}}`, `{{AUTH_OAUTH2_TOKEN}}` or `{{AUTH_COOKIES}}`, depending on its type. They are resolved only while sending; stored requests, responses and errors are redacted.
- **Functional scenarios.** One `api_request` step is stored in this form. Several steps stay in `steps` and run in order in one session: `target` is the path, `endpoint_method` the method, `input_data` holds the other request fields, and `assertions` uses the fields above. The expected results apply to the last response. The first step that fails ends that scenario, not the run.
- **Evidence.** `response_snapshot` holds `step_results` with each assertion's outcome, and `scenario` with the scenario, capability and plan IDs.
