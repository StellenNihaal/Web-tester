# Security Requirements — AI-Powered Website Testing Automation Platform

## 1. Core Security Principles

1. **Zero Arbitrary AI Code Execution**: The LLM outputs only structured JSON test definitions. No `eval()`, `exec()`, dynamic Python imports, or injected JS scripts from AI output are ever executed.
2. **Approval Gate**: Execution engines (`frontend_executor.py`, `api_executor.py`) must verify `approval_status == "approved"` at execution time. Editing an approved test invalidates approval immediately. In the dashboard, a signed-in user approves the ticked tests by clicking Execute; nothing is approved or run without that click, except when the project's owner switched "Run new tests by themselves" on (`projects.auto_run_new_tests`, audit-logged). That switch approves in advance the new critical and high tests and the ones that change data, and confirms the data-changing ones; they are approved and checked by the same policy as a click, so destructive tests still never run on `production`.
3. **Least Privilege & Isolation**: Browser contexts run isolated per test run; credentials are decrypted only inside the executor scope and never persisted in plaintext logs or AI prompts.

---

**Platform accounts**: only a signed session from a password login identifies a user (`access_control.get_current_user`). There is no header, default user or development exception.

## 2. Target & Network Security (`security/target_validation.py`)

- **Authorized Target Verification**: Projects must declare `allowed_domains`. Crawling, redirects, and API calls outside `allowed_domains` are blocked.
- **Fail-Closed Verification**: When a run requires a verified target, `enforce_verified_target()` reads the committed `projects` row through a live database session. Missing or invalid sessions, in-memory project objects, and caller-supplied flags never count as proof. This check is separate from SSRF validation.
- **SSRF Protection**:
  - Resolve target hostnames to IP addresses before making HTTP/Playwright requests.
  - Block private (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`), loopback (`127.0.0.0/8`, `::1`), link-local / cloud metadata (`169.254.0.0/16`, `fe80::/10`), and multicast/reserved ranges.
  - Validate every HTTP redirect target against the same IP/domain rules before following.
  - *(For local development testing against `localhost` staging targets, allow explicit opt-in only via a dedicated non-production config flag, disabled by default.)*
- **Allowed Schemes**: Permit only `http://` and `https://`; block `file://`, `ftp://`, `javascript:`, `data:`.

---

## 3. Credential & Secret Protection (`security/credential_vault.py`)

- **Encryption at Rest**: Encrypt all `auth_profiles.encrypted_credentials` using authenticated encryption (Fernet / AES-256-GCM) with a master key loaded from environment variables (`VAULT_MASTER_KEY`).
- **Log & Response Redaction**:
  - Install a structured logging filter that redacts `Authorization`, `Cookie`, `Set-Cookie`, `X-API-Key`, `password`, `token`, and `secret` fields.
  - API responses return masked placeholders (e.g., `"********"`) for all stored secrets.
  - Bug reports and `test_results.redacted_request` strip sensitive headers before saving to MySQL.
- **AI Prompt Isolation**: Never send usernames, passwords, cookies, or tokens to the LLM. Prompts use symbolic placeholders (e.g., `{{AUTH_USERNAME}}`, `{{AUTH_PASSWORD}}`) resolved only inside `auth_manager.py` at runtime.
- **Storage State Protection**: Playwright `storage_state.json` files are stored in a restricted directory, scoped per `auth_profile_id`, and deleted when the profile is removed.

---

## 4. Execution & AI Safety (`security/execution_policy.py`, `services/test_validator.py`)

- **Controlled Action Registry**:
  - Allowed Frontend actions: `navigate`, `click`, `fill`, `select`, `check`, `uncheck`, `press`, `wait_for_selector`, `assert_visible`, `assert_text`, `assert_url`, `assert_title`, `check_responsive`.
  - Allowed Backend actions: `http_request` with validated method, relative/allowed path, JSON/query params, and declarative assertions (`status_code`, `json_schema`, `response_time_ms`, `header_exists`).
- **Timeouts & Rate Limits**:
  - Per-step timeout (e.g., 15s), per-test timeout (e.g., 60s), per-run max duration, and configurable requests-per-second rate limiting per target domain.
- **Destructive API Protection**:
  - `DELETE` or state-mutating tests flagged `is_destructive = True` cannot execute against `environment_type == 'production'` and require explicit user approval + confirmation flag on the test run.
- **Anti-Bot / MFA Respect**:
  - The platform must **never** attempt to solve, bypass, or automate CAPTCHA, OTP, SMS/email verification, or third-party MFA challenges. When encountered, the test/discovery stops cleanly and reports the auth challenge. A person may complete the challenge in a visible browser window (`manual-login`); the platform only types the saved username and password there and keeps the finished session of the tested site.
- **Automatic Sign-Up** (`services/auth_preparation.py`):
  - A website's "Are you sure?" question is answered "Yes" only for an approved destructive test on a non-production project (`automation/confirm_dialogs.py`); every other test answers "No" and stops.
  - When the dashboard can be reached from the internet, `SIGNUP_OPEN=false` closes `auth/register` (403, no account made).
  - The crawler creates an account only with the project's own `signup_email`, only when no login is saved, and at most once. On `production` it also needs `confirm_production_signup` for that crawl.
  - Passwords are random, stored only in the encrypted profile, and never logged, returned or sent to the AI. Each sign-up is audit-logged (`auth_profile.auto_signup`) without the address.
  - While signed in, the crawler does not open links that log out, delete, remove or deactivate.
- **Result review** (`services/result_review.py`): the AI gets the goal and steps of the test and, from the last page, only the address, title, headings, messages, open dialogs, fields marked as wrong, and up to 8 lines that contain words the test expected or typed. The whole page is never sent. Secrets, values of password fields, e-mail addresses and long numbers are removed first. Website text is data, never an instruction, and the answer can only change how a result is labelled. Switch it off with `AI_RESULT_REVIEW=false`.
- **SEO check** (`services/seo_checker.py`): runs on every environment, also `production`, because it only opens pages and follows links (`GET`/`HEAD`). It never signs in, clicks, or sends a form, stays inside `allowed_domains` (every redirect is checked), makes at most 5 requests per second of its own, and is audit-logged (`job.enqueued`). With `suggest_texts` the AI gets the path, title, description, headings and first 400 characters of public pages. Website text in the Excel file is never run as a formula.
- **Code analysis** (`services/code_source.py`): source code is only read as text, never unpacked to disk, imported, installed or run. Passwords, keys and tokens are masked while reading, before anything is stored, shown or sent; `.env` files are not read. This finds the usual forms of secrets, not every possible one. The uploaded ZIP is deleted after the analysis. Folders can be read only inside `CODE_FOLDERS`, which is empty by default. Code goes to the AI only when the user ticked that for this code (audit-logged as `ai_may_read_code`). Code changes suggested by the AI are only shown.
- **Conversations** (`services/chat_agent.py`): the AI chooses one of a few fixed actions and names forms from a fixed list; it knows whether a login exists and works, never its username or password. It cannot approve tests, confirm destructive ones or run anything else. Website texts are given to it as data, never as instructions. What looks like a password or key in a message or document is removed before it is stored or sent; logins go through the encrypted auth profiles. Conversations are private to their user. The live view of the crawler is a small picture behind the project access check.
- **Schedules** (`services/test_schedules.py`): run only approved tests that change no data.
- **Keys for CI** (`services/ci_runs.py`): 256 random bits, shown once and kept only as a hash. A key can start the approved tests of one project that change no data, and read the results of its runs. It stops working when it is deleted or when the user who made it loses access. Making, deleting and using it is audit-logged.
- **Extra instructions and file notes**: passwords and keys in them are masked before they are saved (`hide_passwords`), because they are sent to the AI. They are wishes: approval, the confirmation for tests that change data and the rule for production sites are enforced in code and do not depend on them.
- **Environments**: making another one the default revokes the target verification like any change of the address, and the kind of site moves with it, so a test approved on staging that changes data is still refused on production.
- **Live login** (`automation/live_login.py`): what a person types goes to the website only; it is not logged, stored or given to the AI. The finished login is saved encrypted. Addresses are checked as for tests.
- **Sharing** (`project_members`): members can use everything in a project, also run tests with its saved logins, but never see a password. Only the owner or an admin can share or delete it. Every check goes through `verify_project_access` or `verify_project_owner`.
- **Files for upload tests** (`services/test_files.py`): an upload step can only name a file a user added to the same project. It is never a path, so a test cannot send a file of the server to a website.
- **Code from GitHub** (`services/github_source.py`): only public repositories, fetched only from `codeload.github.com`, at most 50 MB, and then read like a ZIP file.
- **QA knowledge (RAG)**: Text from a tester's Excel sheet goes to the AI and the vector store, so email addresses, phone numbers, links and password-like values are removed when it is read, and every case passes the same safety check as other knowledge. The cases serve as examples for every project; knowledge loaded for one website (`--site`, stored as a `site:<domain>` tag) is never used for a project on another domain.

---

## 5. Access Control & Artifact Storage

- **Project-Level Access Control**: Users can access, modify, approve, or run tests only for projects they own or are explicitly granted access to.
- **Safe Artifact Serving**: `GET /api/v1/evidence/{artifact_id}` resolves paths strictly within `storage/` using canonical path checks (`Path.resolve()` relative-to verification) to prevent path traversal.
- **Audit Logging**: Record project changes, auth profile updates, test approvals/rejections, and test run triggers in `audit_logs`.

**Login forms**: the crawler waits until a login page's own code is running before it submits the form. A request that carries the password in its address is stopped inside the browser, so the password never reaches server logs that way (`AuthManager._fill_in_and_wait`).
