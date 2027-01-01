# Frontend Implementation Report

> **History.** The pages below were the first version. Everything about a project is now a tab next to its conversation: see [FRONTEND_ARCHITECTURE.md](FRONTEND_ARCHITECTURE.md).

## 1. Completed Pages & Routes

> Navigation changed later: the sidebar now has five modules (SEO Testing came last), and test cases, approvals, executions and reports are steps inside Frontend Testing and Backend Testing. See `docs/FRONTEND_ARCHITECTURE.md` for the current addresses; the old list addresses below redirect.

| Route | Component | Purpose |
|---|---|---|
| `/login` | `LoginPage` | Workspace authentication via FastAPI `X-User-Email` header, `sessionStorage` session, validation, and redirect to `/` |
| `/` | `DashboardPage` | Live aggregated metrics (projects, discovered pages/endpoints, test cases, approvals, runs, pass/fail), charts, and recent activity tables |
| `/projects` | `ProjectsPage` | Project listing, search, environment filtering, Create/Edit modal, and Delete confirmation |
| `/projects/:projectId` | `ProjectDetailPage` | Project asset counts, metadata, Edit modal, and Delete confirmation |
| `/frontend-testing` | `FrontendTestingPage` | Website URL configuration, crawl depth/page/timeout/viewport settings, discovery progress & history, discovered pages table, and DOM details modal |
| `/backend-testing` | `BackendTestingPage` | OpenAPI JSON/YAML import (URL, file, paste), Postman v2.1 import, browser network capture, endpoint search/filters, and schema details modal |
| `/test-cases` | `TestCasesPage` | Separate Frontend and Backend AI test generation sections, discovered asset selection, `max_cases`/`focus` options, and generated test details modal (without auto-execution) |
| `/approvals` | `ApprovalsPage` | Test review queue, module/status filters, individual & batch approval, destructive confirmation guard, rejection modal, and approval history |
| `/test-cases/:testCaseId` | `TestCaseDetailPage` | Full test case details, execution eligibility banner, JSON/metadata editor with version bump & approval invalidation |
| `/executions` | `ExecutionsPage` | Separate Frontend and Backend execution triggers for approved tests only, auth profile/viewport/async options, and execution history |
| `/executions/:runId` | `ExecutionDetailPage` | Live 2.5s HTTP polling progress, summary cards, per-test results, and evidence links |
| `/reports` | `ReportsPage` | Bug report summary cards, module/severity/status filters, inline status updates, and authorized PDF/Excel exports |
| `/reports/:reportId` | `BugDetailPage` | Expected vs. actual results, authorized screenshot/video/trace viewers, execution logs, and AI-assisted explanation |
| `/settings` | `SettingsPage` | User Profile, encrypted Frontend/Backend Authentication Profiles, Environment Configuration (`GET /health`), and Project Settings (`PATCH /api/v1/projects/{id}`) |

---

## 2. Design System & Layout

- **Theme**: Light SaaS dashboard (`#f8fafc` slate canvas, white surfaces, slate neutrals, `#2563eb` blue primary accent) built with Tailwind CSS v4 (`@tailwindcss/vite`) and `lucide-react` icons.
- **Reusable UI Primitives** (`src/components/ui/`): `Button`, `Card`, `CardHeader`, `CardBody`, `StatCard`, `DataTable`, `Input`, `Textarea`, `Select`, `Checkbox`, `Modal`, `ConfirmDialog`, `ToastProvider`/`useToast`, `LoadingSpinner`, `LoadingState`, `EmptyState`, `Badge`.
- **Layout** (`src/components/layout/`): Responsive `Sidebar` (fixed desktop + mobile slide-over drawer), `TopBar` (API connectivity badge, user identity, Logout), `PageHeader`, and `AppLayout`.

---

## 3. API Integration Summary

- **Base Client** (`src/api/client.ts`): Attaches `X-User-Email` from `sessionStorage`, routes through Vite's `/api` proxy (`http://127.0.0.1:8000`), and triggers automatic logout on `401 Unauthorized`.
- **Protected Blobs** (`src/api/reportsApi.ts`): `fetchAuthorizedBlob()` attaches `X-User-Email` when fetching screenshots, videos, Playwright traces (`/api/v1/evidence/{id}`), and PDF/Excel exports (`/api/v1/projects/{id}/reports/export`).

---

## 4. Test & Verification Results

1. **Vitest Unit & Integration Suite** (`npm test`):
   - **9 test files, 10 tests passed** (`App.test.tsx`, `ProjectsPage.test.tsx`, `FrontendTestingPage.test.tsx`, `BackendTestingPage.test.tsx`, `TestCasesPage.test.tsx`, `ApprovalsPage.test.tsx`, `ExecutionsPage.test.tsx`, `ReportsPage.test.tsx`, `SettingsPage.test.tsx`).
2. **TypeScript & Vite Production Build** (`npm run build`):
   - `tsc -b && vite build` **succeeded in 7.24s** with 0 errors.
3. **Live Playwright Chromium E2E Verification** (against running FastAPI `8000` + MySQL + Vite `5173`):
   - Verified login, Dashboard metrics & `API Connected` badge, all 9 sidebar routes, all 4 Settings tabs, desktop (`1280x800`) and mobile (`375x812`) zero horizontal overflow, and logout.
   - **Console errors**: `0`
   - **Page errors**: `0`

---

## 5. Remaining Limitations & Backend Notes

1. **User Authentication**: The backend uses `X-User-Email` header resolution rather than password/JWT login, registration, or password reset; User Profile editing in `/settings` is therefore read-only.
2. **Dashboard Aggregation**: The backend has no single `/api/v1/dashboard/summary` endpoint, so `DashboardPage` aggregates metrics across per-project endpoints.
3. **Frontend Discovery Auth Profile**: `POST /api/v1/projects/{id}/frontend/discover` does not yet accept `auth_profile_id` in the backend schema; the selector on `/frontend-testing` notes this honestly.
4. **Live Execution Polling**: Uses 2.5s HTTP polling on `/api/v1/runs/{id}` since the backend does not expose WebSockets or SSE.
