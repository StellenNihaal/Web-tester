# Frontend Architecture (`docs/FRONTEND_ARCHITECTURE.md`)

## 1. Module Structure (`frontend/dashboard/src/`)

- **Entry & Routing**: `main.tsx`, `App.tsx` (React Router v6 wrapped in `ToastProvider`, `AuthProvider`, `ProtectedRoute`, `BackgroundJobsProvider`, and `AppLayout`).
- **Layout Shell (`components/layout/`)**: `AppLayout.tsx`, `Sidebar.tsx`, `TopBar.tsx` (includes API health badge and global `Jobs` indicator), `PageHeader.tsx`.
- **Reusable UI Kit (`components/ui/`)**: `Button.tsx`, `Card.tsx`, `Feedback.tsx`, `FormInputs.tsx`, `Modal.tsx`, `Panels.tsx` (messages, job progress, foldable cards and groups, result bars, number strips), `Table.tsx`, `Toast.tsx`.
- **Page layout rules**: the list a user works with comes first; forms used once (login, generating tests, adding endpoints) fold away when there is already something saved or listed, and keep what was typed. Runs and reports are named by test batch, with the run number small. Titles are shown without their bracketed code (`plainTitle`) and states in plain words (`statusLabel`). Technical data is behind a "Technical details" or "More options" line.
- **Global State & Auth**:
  - `auth/AuthContext.tsx`: session state (`wt_session` cookie + `sessionStorage` email), the user's name, login/register/logout.
  - `theme.ts` + `index.css`: five looks, "Studio" (default: near-black sidebar, warm paper, serif titles, black main buttons, deep teal accent), "Soft Light" (off-white, grey and soft blue; large cards, segmented controls via `wt-segmented`/`wt-segment`, filled form fields, spacious type-led layout), "Glass" (frosted see-through panels on a soft colour backdrop, floating sidebar and top bar), "Indigo Studio" and "Classic", picked in the Look menu at the bottom of the sidebar and kept in `localStorage` (`wt-look`). Indigo Studio sets `html[data-theme='indigo']`, which swaps Tailwind's blue and slate colour variables for violet and an indigo grey, and reshapes the shared parts through `wt-*` class hooks (sidebar, top bar, cards, buttons, tables, windows). Pages and behaviour are the same in each. `Modal` renders through a portal on `document.body`, so a frosted (backdrop-filter) panel never traps a window inside itself.
  - `context/BackgroundJobsContext.tsx`: polls `/api/v1/jobs/active` independently of route navigation, handles tab visibility throttling, and fires deduplicated completion/failure toasts. `testsInRuns` (components/testing/grouping.ts) reads the `test_case_ids` of active run jobs, so a test already running shows "Running" and cannot be started again. `runningRuns.ts` matches each active run job to its run by `result_reference.run_id`.
- **Feature Pages (`pages/`)**:
  - `StartPage.tsx`, `ProjectHome.tsx`, `ChatPage.tsx`, `ActivityPage.tsx`, `SchedulesPage.tsx`, `DashboardPage.tsx`, `ProjectsPage.tsx`, `SettingsPage.tsx`, `LoginPage.tsx`, and `OldAddress.tsx`
  - There are no separate Frontend Testing, Backend Testing or SEO Testing modules any more. Everything about a project is a tab next to its conversation.
- **Tabs of a project** (`components/chat/DetailsPanel.tsx`; the tools behind them are in `components/project/`). Each tab is `?tab=`; `places.ts` builds the addresses, `usePanel.ts` reads them:

  | `tab` | Component | Holds |
  |---|---|---|
  | `setup`, `exploration`, `plan`, `run` | `components/chat/` | The four steps |
  | `tests` | `ProjectTests.tsx` | All test cases by use case, run or edit the ticked ones, and the tests out of use |
  | `case` (`&test=`) | `TestCasePanel.tsx` | Edit a test, mark it as data-changing or not, put it out of use |
  | `test` (`&run=&test=`) | `TestView.tsx` | One result: plan, recording, script, analysis, logs |
  | `runs` | `ProjectRuns.tsx` | Past runs, stop a waiting or running one |
  | `report` (`&run=`) | `RunReport.tsx` | Report of a run with PDF and CSV |
  | `bugs`, `bugs` with `&bug=` | `BugList.tsx`, `BugDetail.tsx` | Bug reports of website and API tests, one bug |
  | `website` | `WebsitePanel.tsx` | Crawl settings, saved logins, pages found, write tests for chosen pages |
  | `api` | `ApiPanel.tsx` | Import OpenAPI or Postman, capture from the browser, API logins, endpoints, write tests |
  | `seo` | `SeoPanel.tsx` | SEO check and its reports |
  | `code` | `CodePanel.tsx` | Code analysis |
  | `insights`, `sources` | `components/chat/` | Results over time; code and documents |
  | `general`, `environment`, `behavior`, `files`, `github` | `components/settings/` | Settings |
- **App settings** (`/settings?section=`, parts in `components/appSettings/`): `account` (name, password, sign out), `appearance` (look), `models` (which AI services have a key, from `GET /ai/models`), `projects` (links to the settings tabs of each project) and `status` (`GET /health` in plain words). Nothing that belongs to one project is edited here.

  The tools lay themselves out by the width of the panel (container queries), not of the window, because the panel can be dragged.
- **Writing tests** (`components/project/GenerateTests.tsx`): the card "Write new tests" of the Website and API tabs, for all or for the ticked pages or endpoints. `useFinishedJob.ts` loads tests and numbers again when a job of the project ends.
- **Running tests**: new tests are approved by themselves; the server still refuses every test that is not approved. Tests that change data need a confirmation first and never start on production. API tests use the newest active API login of the project, also in schedules and automatic runs.
- **Old addresses**: `OldAddress.tsx` catches every unknown address and sends the ones of the old portal (`/frontend-testing/...`, `/backend-testing/...`, `/seo-testing`, `/code-analysis`, `/executions`, `/reports`, `/projects/:id` and so on) to the matching tab.
- **Navigation**: `/` starts a conversation about a new website, `/?project=:projectId` one about a project, and `/chat/:sessionId` holds it (`ChatPage.tsx`, parts in `components/chat/`; it asks the API every 2 s while something is going on). `/dashboard` is Home, `/projects` lists all projects (`ProjectsPage.tsx`: latest results, last activity, source and type from `GET /projects/list-facts`; the menu of a row edits, tests or deletes it), `/schedules` lists the schedules. The sidebar scrolls without a visible scrollbar. Its button folds it to a strip of icons on wide screens (`folded` in `AppLayout.tsx`, kept in `localStorage` as `wt-sidebar-hidden`); on small ones it slides over the page. It has two forms: for all projects (Home, All Projects, Test Schedules, Settings, recent projects) and for the open project (Sources, Test Cases, Test Runs, Bugs, Insights, all as tabs; the submenu Testing Tools with Website, API, SEO Check and Code Analysis; the submenu Settings; Share, its conversations, the onboarding checklist and the Activity Log `/activity`). `ProjectHome.tsx` (`/?project=:projectId&tab=`) and `ChatPage.tsx` share `components/chat/DetailsPanel.tsx`: four fixed tabs and, from its + menu, the tabs of `ExtraTabs.tsx`. Closing the panel or giving it the whole width slides the sides (`wt-split` in `index.css`). The line between both sides can be dragged (`Splitter.tsx`); `useChatWidth.ts` keeps the width in this browser. A click on a test of a run opens it as a tab (`TestView.tsx`, address `?tab=test&run=&test=`): the plan, edited in place (`TestPlan.tsx`), live browser or video with a timeline (`TestPlayer.tsx`, times from `testActions.ts`), the test's Playwright script from the server, analysis, run log, requests, console, earlier results and `BugTicket.tsx`. `AnswerScreens.tsx` shows forms and screens inside an answer of the conversation. `RunPanel.tsx` shows the tests of a run in `TestView`; while it runs, it follows the running test until the user picks another one. Its second view is a map of the pages (`PageMap.tsx`, `pageFlow.ts`). The live browser (`LiveParts.tsx`) reads from `liveFeed.ts`, which keeps one connection per job for the pictures and one for the steps, however many parts show them; `useRunJobs.ts` finds the jobs. Counts come from `useProjectOverview`.

---

## 2. Frontend Data & Navigation Flow

```mermaid
flowchart LR
    App["App.tsx"] --> Auth["AuthProvider + ProtectedRoute"]
    Auth --> JobsCtx["BackgroundJobsProvider (/api/v1/jobs/active)"]
    JobsCtx --> Layout["AppLayout (Sidebar + TopBar)"]
    Layout --> Pages["Pages (Start, Conversation, Home, Projects, Schedules, Activity)"]
    Pages --> ApiClient["api/client.ts (fetch + credentials: include)"]
    ApiClient --> Backend["FastAPI /api/v1/*"]
```

---

## 3. Identified Frontend Architecture Notes
- `src/api/` contains two overlapping API helper modules (`reports.ts` alongside `reportsApi.ts`), which should be consolidated over time without breaking active imports.
