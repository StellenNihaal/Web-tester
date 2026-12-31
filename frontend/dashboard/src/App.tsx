import { useCallback, useEffect, useState } from 'react';
import { Navigate, Route, Routes, useSearchParams } from 'react-router-dom';
import { fetchHealthStatus } from './api/health';
import { AuthProvider, useAuth } from './auth/AuthContext';
import { ProtectedRoute } from './components/auth/ProtectedRoute';
import { AppLayout } from './components/layout/AppLayout';
import { ToastProvider } from './components/ui';
import { BackgroundJobsProvider } from './context/BackgroundJobsContext';
import { ActivityPage } from './pages/ActivityPage';
import { BugDetailPage } from './pages/BugDetailPage';
import { ChatPage } from './pages/ChatPage';
import { CodeAnalysisPage } from './pages/CodeAnalysisPage';
import { DashboardPage } from './pages/DashboardPage';
import { ExecutionDetailPage } from './pages/ExecutionDetailPage';
import { ExecutionReportDetailPage } from './pages/ExecutionReportDetailPage';
import { InsightsPage } from './pages/InsightsPage';
import { LoginPage } from './pages/LoginPage';
import { ProjectDetailPage } from './pages/ProjectDetailPage';
import { ProjectsPage } from './pages/ProjectsPage';
import { SchedulesPage } from './pages/SchedulesPage';
import { SeoTestingPage } from './pages/SeoTestingPage';
import { SettingsPage } from './pages/SettingsPage';
import { SourcesPage } from './pages/SourcesPage';
import { StartPage } from './pages/StartPage';
import { TestCaseDetailPage } from './pages/TestCaseDetailPage';
import { TestingModulePage } from './pages/TestingModulePage';

function StartPageOfProject() {
  const [params] = useSearchParams();
  return <StartPage key={params.get('project') ?? 'new'} />;
}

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
            {/* A new start for every project: nothing typed for one goes to another. */}
            <Route path="/" element={<StartPageOfProject />} />
            <Route path="/chat/:sessionId" element={<ChatPage />} />
            <Route path="/schedules" element={<SchedulesPage />} />
            <Route path="/sources" element={<SourcesPage />} />
            <Route path="/insights" element={<InsightsPage />} />
            <Route path="/activity" element={<ActivityPage />} />
            <Route
              path="/dashboard"
              element={<DashboardPage onHealthUpdate={setApiHealthy} />}
            />
            <Route path="/projects" element={<ProjectsPage />} />
            <Route path="/projects/:projectId" element={<ProjectDetailPage />} />
            <Route
              path="/frontend-testing/*"
              element={<TestingModulePage key="frontend" module="frontend" />}
            />
            <Route
              path="/backend-testing/*"
              element={<TestingModulePage key="backend" module="backend" />}
            />
            <Route path="/code-analysis" element={<CodeAnalysisPage />} />
            <Route path="/seo-testing" element={<SeoTestingPage />} />
            {/* Addresses from before the steps moved into the two testing modules. */}
            <Route path="/test-cases" element={<Navigate to="/frontend-testing/test-cases" replace />} />
            <Route path="/approvals" element={<Navigate to="/frontend-testing/test-cases" replace />} />
            <Route path="/executions" element={<Navigate to="/frontend-testing/execution" replace />} />
            <Route path="/execution-reports" element={<Navigate to="/frontend-testing/reports" replace />} />
            <Route path="/reports" element={<Navigate to="/frontend-testing/bugs" replace />} />
            <Route path="/test-cases/:testCaseId" element={<TestCaseDetailPage />} />
            <Route path="/executions/:runId" element={<ExecutionDetailPage />} />
            <Route path="/execution-reports/:runId" element={<ExecutionReportDetailPage />} />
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
