import { useCallback, useEffect, useState } from 'react';
import { Route, Routes, useSearchParams } from 'react-router-dom';
import { fetchHealthStatus } from './api/health';
import { AuthProvider, useAuth } from './auth/AuthContext';
import { ProtectedRoute } from './components/auth/ProtectedRoute';
import { AppLayout } from './components/layout/AppLayout';
import { ToastProvider } from './components/ui';
import { BackgroundJobsProvider } from './context/BackgroundJobsContext';
import { ActivityPage } from './pages/ActivityPage';
import { ChatPage } from './pages/ChatPage';
import { DashboardPage } from './pages/DashboardPage';
import { LoginPage } from './pages/LoginPage';
import { OldAddress } from './pages/OldAddress';
import { ProjectsPage } from './pages/ProjectsPage';
import { SchedulesPage } from './pages/SchedulesPage';
import { SettingsPage } from './pages/SettingsPage';
import { StartPage } from './pages/StartPage';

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
            <Route path="/activity" element={<ActivityPage />} />
            <Route
              path="/dashboard"
              element={<DashboardPage onHealthUpdate={setApiHealthy} />}
            />
            <Route path="/projects" element={<ProjectsPage />} />
            <Route path="/settings" element={<SettingsPage />} />
            {/* Bookmarks and links from before everything moved into the project page. */}
            <Route path="*" element={<OldAddress />} />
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
