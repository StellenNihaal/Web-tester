# Frontend Architecture (`docs/FRONTEND_ARCHITECTURE.md`)

## 1. Module Structure (`frontend/dashboard/src/`)

- **Entry & Routing**: `main.tsx`, `App.tsx` (React Router v6 wrapped in `ToastProvider`, `AuthProvider`, `ProtectedRoute`, `BackgroundJobsProvider`, and `AppLayout`).
- **Layout Shell (`components/layout/`)**: `AppLayout.tsx`, `Sidebar.tsx`, `TopBar.tsx` (includes API health badge and global `Jobs` indicator), `PageHeader.tsx`.
- **Reusable UI Kit (`components/ui/`)**: `Button.tsx`, `Card.tsx`, `Feedback.tsx`, `FormInputs.tsx`, `Modal.tsx`, `Panels.tsx` (messages, job progress, foldable cards and groups, result bars, number strips), `Table.tsx`, `Toast.tsx`.
- **Page layout rules**: the list a user works with comes first; forms used once (login, generating tests, adding endpoints) fold away when there is already something saved or listed, and keep what was typed. Runs and reports are named by test batch, with the run number small. Titles are shown without their bracketed code (`plainTitle`) and states in plain words (`statusLabel`). Technical data is behind a "Technical details" or "More options" line.
- **Global State & Auth**:
  - `auth/AuthContext.tsx`: session state (`wt_session` cookie + `sessionStorage` email), login/register/logout.
  - `theme.ts` + `index.css`: four looks, "Soft Light" (default: off-white, grey and soft blue; large cards, segmented controls via `wt-segmented`/`wt-segment`, filled form fields, spacious type-led layout), "Glass" (frosted see-through panels on a soft colour backdrop, floating sidebar and top bar), "Indigo Studio" and "Classic", picked in the top bar's Look menu and kept in `localStorage` (`wt-theme`). Indigo Studio sets `html[data-theme='indigo']`, which swaps Tailwind's blue and slate colour variables for violet and an indigo grey, and reshapes the shared parts through `wt-*` class hooks (sidebar, top bar, cards, buttons, tables, windows). Pages and behaviour are the same in each. `Modal` renders through a portal on `document.body`, so a frosted (backdrop-filter) panel never traps a window inside itself.
  - `context/BackgroundJobsContext.tsx`: polls `/api/v1/jobs/active` independently of route navigation, handles tab visibility throttling, and fires deduplicated completion/failure toasts. `testsInRuns` (components/testing/grouping.ts) reads the `test_case_ids` of active run jobs, so a test already running shows "Running" and cannot be started again. On a batch or run page, `RunningNow` (components/testing/RunningNow.tsx) lists the tests of its active runs: the one running, the ones waiting, and "N of M finished" with a percentage. It matches each run job to its run by `result_reference.run_id` and counts a test done once the run has its result.
- **Feature Pages (`pages/`)**:
  - `DashboardPage.tsx`, `ProjectsPage.tsx`, `ProjectDetailPage.tsx`
  - Execution step (`ExecutionsPage.tsx`): one line per test batch. `ExecutionDetailPage.tsx` shows either one run (`execution/:runId`, linked from reports) or a batch (`execution/batch/:number`) with the newest result of each of its tests, the one that ran last on top with a "Latest run" label (`latestRunFirst` in `grouping.ts`)
  - Inspect on a test (`TestCasesPage.tsx`) says why the test is or is not destructive and has a "Mark as destructive" / "Mark as not destructive" button; the choice keeps the test ready to run
  - `ResultWindow.tsx` (Inspect on a result) marks each step as worked, did not work or not run, with the runner's notes, and shows the AI's answer to "Is this what the test was looking for?". "Run again" starts that one test with the same login and screen size (a destructive test asks first); the batch page shows the new result when it is done
  - `TestCasesPage.tsx` and `ExecutionDetailPage.tsx` show priority (P0 to P3) and severity of each test; the execution page can filter by severity and reads both from the test case list
  - `TestingModulePage.tsx`: the shell of the Frontend Testing and Backend Testing modules (project picker, the four steps, nested routes). The step pages below render inside it with `module` and `project` props and only show that module's data:
    1. `FrontendTestingPage.tsx` (login, crawl) or `BackendTestingPage.tsx` (login, API import)
    2. `TestCasesPage.tsx` (generate, execute), `TestCaseDetailPage.tsx` (edit, reject)
    3. `ExecutionsPage.tsx`, `ExecutionDetailPage.tsx`
    4. `ExecutionReportsPage.tsx`, `ExecutionReportDetailPage.tsx`, `ReportsPage.tsx` (bugs), `BugDetailPage.tsx`
  - `SeoTestingPage.tsx`: the SEO Testing module on one page (choose a crawl, run the check, read and download the report). Without a crawl, one button starts a signed-out crawl that continues with the check (`check_seo`)
  - `SettingsPage.tsx` (opened from the user menu in the top bar), `LoginPage.tsx`
- **Crawl batches**: `components/testing/TestCaseGroups.tsx` shows frontend test cases per crawl batch and, inside each batch, per category. Test Cases uses it. Backend tests are grouped by category only. `grouping.ts` holds the grouping and label rules. A ticked test that a batch choice or the search hides is never approved or run.
- **Execute**: there is no approval step. Execute in Test Cases approves exactly the ticked tests (`batch-approve`, with the user and time in the audit log) and then queues one job (`jobs/run-frontend` or `jobs/run-backend`). The server still refuses every unapproved test. Rejected tests cannot be ticked. The column Destructive says Yes or No for every test and can be changed on the edit page. Browser tests are marked by the AI and by fixed rules (`saves_data` and `_looks_destructive`): filling in a form and sending it, deleting, paying. A test of a refusal counts as No unless the AI marked it. API tests count when they delete or the AI marked them. Tests that change data need a confirmation first and are not started on production. Screen size and login are chosen next to the button.
- **Login & Crawl step** (`FrontendTestingPage.tsx`): numbers at a glance on top (pages found, behind the login, public, last crawl), "Next: Test Cases" as the main button once there are pages, and the crawled pages in `components/testing/DiscoveredPageList.tsx`: grouped by page kind, one column heading for all groups so the columns line up, counts in plain words without zeros (`pageContents`), and on a phone one small card per page with Inspect at its top right.
- **Tests being written**: while a generation job of the project runs, `TestCasesPage.tsx` opens a new test batch for it (the next batch number, labelled "being written… N test(s) so far" in `TestBatchSelect`), refreshes the tests and batches every 5 seconds and shows the job's current step. Tests appear part by part as the backend saves them.
- **Execution list**: `ExecutionsPage.tsx` only lists what was executed. Each run is named after the test batch(es) of its tests (`test_batch_numbers` of the runs endpoints); several runs of one batch differ by their time. On a run's page, Inspect opens `components/testing/ResultWindow.tsx` on top of the page: result, video, test details and pictures of one test.
- **Navigation**: the sidebar has five modules: Dashboard, Projects, Frontend Testing, Backend Testing, SEO Testing (`/seo-testing?project=:projectId&report=:reportId`). `useSelectedProject.ts` and `ProjectPicker.tsx` in `components/testing/` hold the project choice all testing modules share. Step addresses are `/{frontend|backend}-testing[/test-cases|/execution|/reports|/bugs][/:id]?project=:projectId`, built by `components/testing/testingPaths.ts`. Without `?project`, the project last used in any module is shown. The old addresses (`/test-cases`, `/approvals`, `/executions`, `/execution-reports`, `/reports`) redirect to the matching Frontend Testing step; approval addresses go to Test Cases.

---

## 2. Frontend Data & Navigation Flow

```mermaid
flowchart LR
    App["App.tsx"] --> Auth["AuthProvider + ProtectedRoute"]
    Auth --> JobsCtx["BackgroundJobsProvider (/api/v1/jobs/active)"]
    JobsCtx --> Layout["AppLayout (Sidebar + TopBar)"]
    Layout --> Pages["Pages (Dashboard, Projects, Frontend Testing, Backend Testing, SEO Testing)"]
    Pages --> ApiClient["api/client.ts (fetch + credentials: include)"]
    ApiClient --> Backend["FastAPI /api/v1/*"]
```

---

## 3. Identified Frontend Architecture Notes
- `src/api/` contains overlapping API helper modules (`reports.ts` alongside `reportsApi.ts`, and `discovery.ts` alongside `frontendDiscovery.ts` and `backendDiscovery.ts`), which should be consolidated over time without breaking active imports.
