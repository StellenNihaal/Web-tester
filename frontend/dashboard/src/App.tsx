import { useCallback, useEffect, useState } from 'react';
import { Route, Routes } from 'react-router-dom';
import { fetchHealthStatus } from './api/health';
import { AuthProvider, useAuth } from './auth/AuthContext';
import { ProtectedRoute } from './components/auth/ProtectedRoute';
import { AppLayout } from './components/layout/AppLayout';
import { ToastProvider } from './components/ui';
import { BackgroundJobsProvider } from './context/BackgroundJobsContext';
import { ApprovalsPage } from './pages/ApprovalsPage';
import { BackendTestingPage } from './pages/BackendTestingPage';
import { BugDetailPage } from './pages/BugDetailPage';
import { DashboardPage } from './pages/DashboardPage';
import { ExecutionDetailPage } from './pages/ExecutionDetailPage';
import { ExecutionReportDetailPage } from './pages/ExecutionReportDetailPage';
import { ExecutionReportsPage } from './pages/ExecutionReportsPage';
import { ExecutionsPage } from './pages/ExecutionsPage';
import { FrontendTestingPage } from './pages/FrontendTestingPage';
import { LoginPage } from './pages/LoginPage';
import { ProjectDetailPage } from './pages/ProjectDetailPage';
import { ProjectsPage } from './pages/ProjectsPage';
import { ReportsPage } from './pages/ReportsPage';
import { SettingsPage } from './pages/SettingsPage';
import { TestCaseDetailPage } from './pages/TestCaseDetailPage';
import { TestCasesPage } from './pages/TestCasesPage';

function AuthenticatedShell() {
  const { isAuthenticated } = useAuth();
  const [apiHealthy, setApiHealthy] = useState<boolean | null>(null);

  const checkHealth = useCallback(async () => {
    try {
      const data = await fetchHealthStatus();
      setApiHealthy(data.status === 'ok' && data.database === 'connected');
    } catch {
      setApiHealthy(false);
    }
  }, []);

  useEffect(() => {
    if (isAuthenticated) {
      void checkHealth();
    }
  }, [isAuthenticated, checkHealth]);

  return (
    <ProtectedRoute>
      <BackgroundJobsProvider>
        <AppLayout apiHealthy={apiHealthy}>
          <Routes>
            <Route
              path="/"
              element={<DashboardPage onHealthUpdate={setApiHealthy} />}
            />
            <Route path="/projects" element={<ProjectsPage />} />
            <Route path="/projects/:projectId" element={<ProjectDetailPage />} />
            <Route path="/frontend-testing" element={<FrontendTestingPage />} />
            <Route path="/backend-testing" element={<BackendTestingPage />} />
            <Route path="/test-cases" element={<TestCasesPage />} />
            <Route path="/test-cases/:testCaseId" element={<TestCaseDetailPage />} />
            <Route path="/approvals" element={<ApprovalsPage />} />
            <Route path="/executions" element={<ExecutionsPage />} />
            <Route path="/executions/:runId" element={<ExecutionDetailPage />} />
            <Route path="/execution-reports" element={<ExecutionReportsPage />} />
            <Route path="/execution-reports/:runId" element={<ExecutionReportDetailPage />} />
            <Route path="/reports" element={<ReportsPage />} />
            <Route path="/reports/:reportId" element={<BugDetailPage />} />
            <Route path="/settings" element={<SettingsPage />} />
          </Routes>
        </AppLayout>
      </BackgroundJobsProvider>
    </ProtectedRoute>
  );
}

export function App() {
  return (
    <ToastProvider>
      <AuthProvider>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/*" element={<AuthenticatedShell />} />
        </Routes>
      </AuthProvider>
    </ToastProvider>
  );
}

export default App;
