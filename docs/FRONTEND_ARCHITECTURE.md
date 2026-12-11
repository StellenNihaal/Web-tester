# Frontend Architecture (`docs/FRONTEND_ARCHITECTURE.md`)

## 1. Module Structure (`frontend/dashboard/src/`)

- **Entry & Routing**: `main.tsx`, `App.tsx` (React Router v6 wrapped in `ToastProvider`, `AuthProvider`, `ProtectedRoute`, `BackgroundJobsProvider`, and `AppLayout`).
- **Layout Shell (`components/layout/`)**: `AppLayout.tsx`, `Sidebar.tsx`, `TopBar.tsx` (includes API health badge and global `Jobs` indicator), `PageHeader.tsx`.
- **Reusable UI Kit (`components/ui/`)**: `Button.tsx`, `Card.tsx`, `Feedback.tsx`, `FormInputs.tsx`, `Modal.tsx`, `Table.tsx`, `Toast.tsx`.
- **Global State & Auth**:
  - `auth/AuthContext.tsx`: session state (`wt_session` cookie + `sessionStorage` email), login/register/logout.
  - `context/BackgroundJobsContext.tsx`: polls `/api/v1/jobs/active` independently of route navigation, handles tab visibility throttling, and fires deduplicated completion/failure toasts.
- **Feature Pages (`pages/`)**:
  - `DashboardPage.tsx`, `ProjectsPage.tsx`, `ProjectDetailPage.tsx`
  - `FrontendTestingPage.tsx`, `BackendTestingPage.tsx`
  - `TestCasesPage.tsx`, `TestCaseDetailPage.tsx`, `ApprovalsPage.tsx`
  - `ExecutionsPage.tsx`, `ExecutionDetailPage.tsx`
  - `ExecutionReportsPage.tsx`, `ExecutionReportDetailPage.tsx`
  - `ReportsPage.tsx`, `BugDetailPage.tsx`, `SettingsPage.tsx`, `LoginPage.tsx`

---

## 2. Frontend Data & Navigation Flow

```mermaid
flowchart LR
    App["App.tsx"] --> Auth["AuthProvider + ProtectedRoute"]
    Auth --> JobsCtx["BackgroundJobsProvider (/api/v1/jobs/active)"]
    JobsCtx --> Layout["AppLayout (Sidebar + TopBar)"]
    Layout --> Pages["Pages (FrontendTesting, TestCases, Approvals, Executions, Reports)"]
    Pages --> ApiClient["api/client.ts (fetch + credentials: include)"]
    ApiClient --> Backend["FastAPI /api/v1/*"]
```

---

## 3. Identified Frontend Architecture Notes
- `src/api/` contains overlapping API helper modules (`reports.ts` alongside `reportsApi.ts`, and `discovery.ts` alongside `frontendDiscovery.ts` and `backendDiscovery.ts`), which should be consolidated over time without breaking active imports.
