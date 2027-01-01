# System Architecture — AI-Powered Website Testing Automation Platform

## 1. Architectural Style

The system uses a **Modular Monolith** backend with asynchronous **Celery + Redis** workers, a **React + TypeScript + Vite** frontend, **MySQL** for persistent relational data, and **Playwright** for browser and API automation.

This avoids premature microservices overhead while keeping strict internal module boundaries so each engine can later be extracted if needed.

---

## 2. High-Level Architecture

```mermaid
flowchart TB
    User["User (Browser)"] --> Nginx["Nginx Reverse Proxy"]
    Nginx --> FE["React + TypeScript Frontend (Vite)"]
    Nginx --> API["FastAPI Modular Monolith"]

    API --> DB[(MySQL 8.0)]
    API --> Redis[(Redis Broker / Cache)]
    API --> Vault["Credential Vault (Encrypted)"]

    Redis --> FEWorker["Celery Frontend Worker"]
    Redis --> BEWorker["Celery Backend Worker"]

    FEWorker --> BrowserEng["Playwright Browser Engine"]
    FEWorker --> FDisc["Frontend Discovery Engine"]
    FEWorker --> FExec["Frontend Playwright Executor"]
    FEWorker --> Evid["Evidence Collector"]

    BEWorker --> BDisc["API Discovery Engine"]
    BEWorker --> BExec["Backend API Executor (APIRequestContext)"]

    API --> AIGen["AI Test Generation Service"]
    AIGen --> Validator["Test Validator & Action Registry"]

    FExec --> Evid
    Evid --> Storage["Storage (Screenshots / Videos / Traces / Reports)"]
    FExec --> Rep["Reporting Engine"]
    BExec --> Rep
    Rep --> DB
```

---

## 3. Folder Structure

```text
Web tester/
│
├── frontend/
│   ├── dashboard/           # Main React + TypeScript + Vite shell & overview
│   ├── projects/            # Project creation, target config, domain verification
│   ├── frontend-testing/    # Website tab of a project: crawl, pages, logins (no separate portal; see docs/FRONTEND_ARCHITECTURE.md)
│   ├── backend-testing/     # API tab of a project: discovery, OpenAPI/Postman import, API logins
│   ├── authentication/      # Auth profile management (frontend & backend)
│   ├── test-cases/          # Review, edit, reject, execute (new tests are approved by themselves; the click starts the ticked ones, or the project's "Run new tests by themselves" switch, see services/auto_run.py)
│   ├── execution/           # Live/polled test run status & logs
│   └── reports/             # Bug reports, screenshots, videos, trace viewer links
│
├── backend/
│   ├── app/
│   │   ├── main.py          # FastAPI entrypoint, middleware, router registration
│   │   ├── config.py        # Pydantic Settings (env vars, DB, Redis, LLM, storage)
│   │   │
│   │   ├── api/             # FastAPI route handlers (thin HTTP layer)
│   │   │   ├── projects.py
│   │   │   ├── frontend_tests.py
│   │   │   ├── backend_tests.py
│   │   │   ├── authentication.py
│   │   │   ├── reports.py
│   │   │   ├── seo.py
│   │   │   ├── code_analysis.py
│   │   │   ├── chat.py, schedules.py
│   │   │   └── project_home.py, uploads.py
│   │   │
│   │   ├── services/        # Business logic & orchestration
│   │   │   ├── website_analyzer.py
│   │   │   ├── route_discovery.py
│   │   │   ├── api_discovery.py
│   │   │   ├── test_generator.py
│   │   │   ├── test_validator.py
│   │   │   ├── report_generator.py, run_report_pdf.py, pdf_kit.py, evidence_files.py
│   │   │   ├── seo_checker.py, seo_rules.py, seo_export.py
│   │   │   ├── code_source.py, code_routes.py, code_rules.py, code_analyzer.py
│   │   │   ├── fix_suggester.py
│   │   │   ├── chat_agent.py, failure_triage.py, requirement_documents.py, live_view.py
│   │   │   ├── test_schedules.py
│   │   │   └── project_overview.py, project_context.py, site_brief.py, github_source.py, test_files.py, activity.py
│   │   │
│   │   ├── automation/      # Playwright & HTTP execution primitives
│   │   │   ├── browser_engine.py
│   │   │   ├── frontend_executor.py
│   │   │   ├── api_executor.py
│   │   │   ├── auth_manager.py
│   │   │   └── evidence_collector.py
│   │   │
│   │   ├── workers/         # Celery app & async task definitions
│   │   │   ├── frontend_worker.py
│   │   │   └── backend_worker.py
│   │   │
│   │   ├── security/        # Encryption, SSRF guard, execution policies
│   │   │   ├── credential_vault.py
│   │   │   ├── target_validation.py
│   │   │   └── execution_policy.py
│   │   │
│   │   ├── models/          # SQLAlchemy ORM models
│   │   ├── schemas/         # Pydantic request/response & AI test JSON schemas
│   │   └── database/        # Engine, session factory, Alembic migrations
│   │
│   ├── tests/               # Pytest unit & integration test suites
│   └── requirements.txt
│
├── storage/
│   ├── screenshots/
│   ├── recordings/
│   ├── traces/
│   └── reports/
│
├── docker/                  # Dockerfiles (backend, frontend, nginx)
└── docker-compose.yml       # Orchestration: mysql, redis, backend, workers, frontend, nginx
```

---

## 4. Core Component Responsibilities

1. **FastAPI Application (`backend/app/api/`)**: Validates HTTP requests via Pydantic, enforces project-level access and security policies, persists state to MySQL, and dispatches long-running tasks to Celery.
2. **Frontend Discovery Engine (`services/website_analyzer.py`, `services/route_discovery.py`)**: Uses `automation/browser_engine.py` to crawl authorized internal routes, extract DOM elements (forms, inputs, buttons, links), detect auth walls, and capture browser network requests. When a page has fields hidden in panels, tabs or pop-ups, `services/page_panels.py` looks inside it: it clicks, one at a time, up to 15 buttons whose name says they only open something ("Create …", "✎", "Edit", "Settings", tabs), never one that acts (Save, Delete, Send, Call, Upgrade, Log out …), within 40 seconds per page. While it does, every request other than GET, HEAD and OPTIONS is stopped in the browser, pop-up windows are closed, confirm dialogs are answered "no", and the page is opened again after each panel. Each field and button a panel showed gets `opened_by` (the button's selector and name); the AI is told to click it first, and a generated test that uses such a field without opening its panel gets that click put in (`click_openers_first` in `services/selector_grounding.py`). Turned off with `CrawlConfig.explore_panels = False`. Each page is read after its first data loads have finished (network quiet, at most 3 seconds), so lists filled by the page and parts hidden for the login used are seen as they are.
3. **Backend Discovery Engine (`services/api_discovery.py`)**: Normalizes endpoints from OpenAPI/Swagger specs, captured browser network logs, Postman collections, and manual imports into a unified endpoint catalog.
4. **AI Test Generation Service (`services/test_generator.py`)**: Sends sanitized discovery metadata (never credentials) to the configured LLM API, requesting structured JSON matching `schemas/` test definitions. For a frontend test the JSON holds a Playwright script. `automation/playwright_script.py` reads it line by line against a fixed list of commands and never executes it as code. New and changed tests are approved by themselves (`approved_by` stays empty for new ones); they still run only when a person, a schedule, CI or the auto-run switch starts them. Frontend tests are asked for in parts of up to 15; each part is validated and saved as soon as the AI answers it, so the tests of a batch appear while the rest are still being written. The job's progress moves while it waits for the AI and says which part it is on. Only 12 pages are described with their fields in one request; each later part describes the form pages that have no tests yet. After validation, `services/selector_grounding.py` replaces a field or button selector the AI guessed with the crawled one it clearly means (same name, label or the form's only Save/Create/Update button); while a test runs, a missing `[name="x"]` field is also looked for by its Livewire, Alpine, Vue or Angular name. When Save brings "The role field is required." in an approved data-changing test that is not about a refused form, `automation/required_fields.py` fills in the named fields (first real choice, a test value, a made-up password that is never reported) and clicks once more. A click that already happened is never repeated by the step retry, so nothing is saved twice. If the website still refuses, the test is blocked as incomplete, not failed. Each prompt also gets LESSONS_FROM_EARLIER_RUNS (`services/site_lessons.py`: fields a form also required, buttons inside menus, selectors that matched nothing, from the latest result of each test; redacted and checked like RAG text) and the project's earlier tests as `already_covered`, so new tests avoid repeats and earlier mistakes. Required text fields a create test left out are added (`choose_required_lists`), and an edit test that "puts back" a made-up value such as "Original Name" restores the real one (`put_back_for_real`). While a test runs, a button inside a closed menu is reached by opening the menu first (`automation/menus.py`), and a "Login" step never uses a sign-in with another service such as Gmail. Causes of blocked or wrongly failed tests that are handled for good: a script error that a page throws while it opens, before the test does anything on it, does not fail a test whose steps and checks passed (the result names it as a separate problem of the page; a test that only opens pages still fails on it); a list step whose value the list does not have gets the list's first real choice, when the tests are written (`use_listed_choices`) and while they run (with a note), and an empty list blocks the test with a plain reason; a button found by its name must be one a user could click, never one covered by an open pop-up or form; a test that uses a part of the page the crawl found hidden, with no button that shows it, is not kept (`unreachable_step`); and a hidden part, a made-up list value or an empty list becomes a lesson for the next tests (`site_lessons.py`).
5. **Test Validator & Controlled Action Registry (`services/test_validator.py`)**: Validates every AI-generated test case against strict Pydantic models and a whitelist of allowed actions (`navigate`, `click`, `fill`, `select`, `assert_visible`, `assert_text`, `assert_url`, `http_request`, etc.). Rejects any unknown action or code-like payload.
6. **Authentication Manager (`automation/auth_manager.py` + `security/credential_vault.py`)**: Decrypts credentials only in-memory inside the worker/executor right before use, performs form login or injects headers/tokens/cookies, and saves isolated `storage_state` files under protected paths.
7. **Execution Engines (`automation/frontend_executor.py`, `automation/api_executor.py`)**:
   - **Frontend Executor**: Verifies `approval_status == "approved"`, runs Playwright steps in an isolated context with tracing/video/console/network listeners enabled. When a click makes the website show a message (an error next to a field, a "Saved" toast), the video scrolls to it, outlines it, names it ("Website says: …") and stays on it for two pauses. When a step goes wrong, a red box with "Problem here: …" marks the element (a red bar when it is missing) for the picture of the problem and the video; the result window shows that picture first under "Where it went wrong". A website's "Are you sure?" after the test's own change is answered by `automation/confirm_dialogs.py`: "Yes" only for an approved destructive test on a non-production project, otherwise "No" and the test is blocked with that reason. A page that asks to choose first ("Please select location", a branch, company or workspace; `automation/choice_pages.py`) is answered when an open-page step lands on it: the option chosen before in the test, otherwise the first, then the wanted page is opened again and the report notes the choice. Choosing only sets where the session works; it saves nothing. A message with only an OK button ("Saved Successfully") that comes up late and still covers the page is closed before the next click or typing step, and also when it comes up while such a step is already waiting (a Playwright locator handler, `close_late_messages`; never a question, never during a check step). A button such as "Append variable" that adds to a filled field changes what the later check expects. A style file the browser refuses (the server sent a web page instead of CSS) is classed `page_asset_problem`: it does not fail the test, and a passed result tells the developers about it.
   - **Step watcher (`automation/step_review.py`)**: fixed rules, no AI. A field must keep what was typed and a click must change something; otherwise the step gets a note. After a step that did not work, the remaining approved steps still run when they can: the next element is there, the page was not left by accident, and nothing that deletes or pays would follow. At most 3 such problems; the first one is the reason in the report. Closing a pop-up that did not come, or looking around (hover, scroll), only gives `PASSED_WITH_WARNINGS`.
   - **AI model** (`services/ai_models.py`): each project has one (`projects.ai_model`), chosen below the message field or under Settings, General. "Automatic" asks Gemini, then OpenRouter, then OpenAI, then Claude, as far as there are keys. A chosen model works alone, and its failure is reported, so no other company gets the data. The model is set around the work (chat answer, job, run, bug explanation) with `ai_models.using(...)`; `GeminiClient.generate_json` reads it, so new code that uses this client follows it by itself. Embeddings always come from Gemini.
   - **AI requests are few** (the free Gemini model allows 20 a day): tests are written 15 per request; a round that fails is asked once more, but not when no requests are left (Gemini's daily limit and the backup both used up). The job then keeps the tests written so far and says why in plain words (`result_reference.note`, exact reason in `result_reference.problem`).
   - **Result review (`services/result_review.py`)**: after each browser test the AI compares the goal of the test with what each step did and what the website said (`AI_RESULT_REVIEW`). It is asked only about results in doubt: a failure, a block, a step that did not work, or a pass while the page still shows an error message or a field marked wrong. A clean pass costs no AI request, so the AI's daily limit is kept for writing tests. It only gives an opinion (`yes`, `no`, `unsure`), which counts only when the words it quotes were on the page. `no` turns a pass into a pass with warnings; `yes` turns a wrong-words check into inconclusive instead of a bug, and a missed action into a pass with warnings when every check passed. It never gives a clean pass, never reports a bug, and never adds or runs a step. Without an answer the result stays as it is.
   - **Backend Executor**: Verifies `approval_status == "approved"`, executes HTTP calls via Playwright `APIRequestContext` with timeouts, rate limits, and destructive-operation guards.
8. **Evidence Manager (`automation/evidence_collector.py`)**: Saves screenshots, `.webm` recordings, `.zip` Playwright traces, and redacted console/network logs to `storage/` and registers paths in MySQL.
9. **Reporting Engine (`services/report_generator.py`)**: Aggregates `test_results` and `evidence_artifacts` into structured `bug_reports` with severity classification and exportable formats (PDF/Excel/CSV/JSON/Markdown). `run_report_pdf.py` lays out the PDF of a run; `pdf_kit.py` holds the look that all PDF files share.
10. **SEO Check (`services/seo_checker.py`, `services/seo_rules.py`, `services/seo_export.py`)**: Opens the public pages of one crawl batch in a phone-sized browser without a login, reads them, `robots.txt`, the sitemap and the links, and saves an `seo_reports` row. `seo_rules.py` is plain Python without browser or AI and alone decides what is a problem and how the score is counted. The AI can only add suggested titles and descriptions. The module shares crawl batches with Frontend Testing and nothing else: no test cases, runs or bug reports.

11. **Code Analysis (`services/code_source.py`, `code_routes.py`, `code_rules.py`, `code_analyzer.py`)**: Reads a project's source code from a ZIP file or an allowed folder, always as text: it is never unpacked, imported, installed or run. Secrets are masked while reading. Fixed rules find addresses and likely bugs; with the user's permission the AI adds problems, which count only when the code they quote is in the file. The API endpoints found become `codebase` endpoints, so the existing test generator, approval and auto-run rules apply to them unchanged. Details: [CODE_ANALYSIS.md](docs/CODE_ANALYSIS.md).
12. **Suggested Fixes (`services/fix_suggester.py`)**: Every new bug report gets steps by fixed rules and, when code was analysed, the places in it. "AI Explanation" can add a change of the code, which is only shown, never applied.
13. **Conversations (`services/chat_agent.py`)**: One place to go from an address to explained results. The order of the steps is fixed in code and every step calls the same function as its own page does, so policy, approval and destructive-test checks stay the same. The AI only turns a free message into one of a few fixed actions (`ChatDecision`), names forms and screens from the fixed list of `chat_screens.py` that the page shows inside the answer, and judges failures (`failure_triage.py`). A plan is approved only by the user's click on the ticked tests. Details: [CHAT_WORKFLOW.md](docs/CHAT_WORKFLOW.md).
14. **Schedules (`services/test_schedules.py`)**: A thread of the Celery worker starts the approved tests of a project at the planned times. Tests that change data are left out.
15. **Project Page (`api/project_home.py`, `services/project_overview.py`)**: One answer with the counts and states the sidebar and the project page show. Requirement documents and the AI's brief of the website (`site_brief.py`) belong to the project and go into every prompt that writes tests (`project_context.py`). Code can come from a public GitHub repository (`github_source.py`) and then takes the same way as a ZIP file. Upload tests may only use the files a user added to the project (`test_files.py`), by name. `activity.py` turns the audit log into sentences.
16. **Sharing (`project_members`)**: The owner can share a project with other users of this installation. Members can do everything except share or delete it; `verify_project_access` and `verify_project_owner` in `security/access_control.py` decide that for every endpoint.
17. **Runs from CI (`api/ci.py`, `services/ci_runs.py`)**: A key of a project lets a workflow, such as a GitHub Action, start the approved tests and read the result. It uses the same function as the schedules, so the same tests are left out.
18. **Live view (`services/live_view.py`)**: While a website test runs, the runner stores a picture whenever the page changes (at most about 12 per second) and the steps, requests and console errors so far. Between two tests it stores which test comes next, and a picture always belongs to the test that is named. The conversation gets both as soon as they change; they are gone when the job ends. The video and the result stay.
19. **Exploration notes (`services/exploration_notes.py`)**: The newest exploration in words, made by fixed rules from the stored pages. The AI's explanation (`site_brief.py`) stands beside it and is marked as such.
20. **Settings of a project**: `services/environments.py` keeps further addresses of the same website and swaps one with the project's own when it becomes the default, so every other part still reads one address from the project. `services/devices.py` gives runs and explorations their browser size. Extra instructions and the notes on test files reach the AI only through `project_context.py`, `site_brief.py` and the chat; they never change what may run.
20. **Checks that prove nothing (`automation/check_strength.py`)**: The runner compares each check with the page before the test acted. When every check was already true then, the test is no clean pass: the AI gets what changed and what stayed the same. Its "yes" keeps the pass, its "no" makes the result inconclusive (never a bug by itself), and without an answer the pass gets a warning.

---

## 5. Module Dependencies

```text
api/* ──▶ services/* ──▶ automation/* ──▶ security/*
  │           │               │
  ▼           ▼               ▼
schemas/*   models/*       storage/
              │
              ▼
          database/* (MySQL + Alembic)

workers/* ──▶ services/* & automation/* (executed asynchronously via Redis/Celery)
```

- **Strict Independence Rule**: `frontend_executor.py` and `api_executor.py` do not depend on each other. Frontend discovery can optionally emit observed XHR/fetch requests to `api_discovery.py` as a data source, without coupling execution.

---

## 6. Deployment Topology

- **Local Development (Windows)**:
  - MySQL & Redis via Docker Compose (or local services)
  - FastAPI via `.venv\Scripts\fastapi.exe dev app/main.py`
  - Celery worker via `.venv\Scripts\celery.exe -A app.workers.celery_app worker --pool=solo -l info` (Windows requires `--pool=solo` or `threads`)
  - React Vite dev server via `npm run dev` (proxying `/api` to FastAPI)
- **Containerized Production (`docker-compose.yml`)**:
  - `nginx` → serves built React static assets and reverse-proxies `/api/` to `backend`
  - `backend` (FastAPI + Uvicorn/Gunicorn)
  - `frontend-worker` & `backend-worker` (Celery with Playwright image for frontend worker)
  - `mysql` (MySQL 8.0 with named volume)
  - `redis` (Redis 7+)
