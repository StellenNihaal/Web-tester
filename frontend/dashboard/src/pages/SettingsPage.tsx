import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { KeyRound, LogOut, Save, Server, Settings as SettingsIcon, User } from 'lucide-react';
import { fetchHealthStatus, type HealthStatus } from '../api/health';
import {
  listProjects,
  updateProject,
  type EnvironmentType,
  type Project,
} from '../api/projects';
import { useAuth } from '../auth/AuthContext';
import { ProjectLogins } from '../components/projects/ProjectLogins';
import { PageHeader } from '../components/layout/PageHeader';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  Input,
  LoadingState,
  Select,
  useToast,
} from '../components/ui';

type SettingsTab = 'profile' | 'auth' | 'environment' | 'project';

export function SettingsPage() {
  const { userEmail, logout } = useAuth();
  const navigate = useNavigate();
  const { showToast } = useToast();

  const [tab, setTab] = useState<SettingsTab>('profile');
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number | null>(null);

  // Project settings form state
  const [projName, setProjName] = useState('');
  const [projBaseUrl, setProjBaseUrl] = useState('');
  const [projApiUrl, setProjApiUrl] = useState('');
  const [projSwaggerUrl, setProjSwaggerUrl] = useState('');
  const [projDomains, setProjDomains] = useState('');
  const [projEnv, setProjEnv] = useState<EnvironmentType>('staging');

  const [loadingInit, setLoadingInit] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const activeProject = projects.find((p) => p.id === selectedProjectId) ?? null;
  const replaceProject = (updated: Project) =>
    setProjects((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));

  const loadInit = useCallback(async () => {
    setLoadingInit(true);
    try {
      const [h, list] = await Promise.all([
        fetchHealthStatus().catch(() => null),
        listProjects(),
      ]);
      setHealth(h);
      setProjects(list);
      if (list.length > 0) {
        setSelectedProjectId((prev) => prev ?? list[0].id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load settings.');
    } finally {
      setLoadingInit(false);
    }
  }, []);

  const fillProjectForm = useCallback(
    (projectId: number) => {
      const proj = projects.find((p) => p.id === projectId);
      if (proj) {
        setProjName(proj.name);
        setProjBaseUrl(proj.base_url);
        setProjApiUrl(proj.api_base_url ?? '');
        setProjSwaggerUrl(proj.swagger_url ?? '');
        setProjDomains(proj.allowed_domains.join(', '));
        setProjEnv(proj.environment_type);
      }
    },
    [projects],
  );

  useEffect(() => {
    void loadInit();
  }, [loadInit]);

  useEffect(() => {
    if (selectedProjectId !== null) {
      fillProjectForm(selectedProjectId);
    }
  }, [selectedProjectId, fillProjectForm]);

  const handleSaveProjectSettings = async (e: FormEvent) => {
    e.preventDefault();
    if (selectedProjectId === null) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await updateProject(selectedProjectId, {
        name: projName.trim(),
        base_url: projBaseUrl.trim(),
        api_base_url: projApiUrl.trim() || null,
        swagger_url: projSwaggerUrl.trim() || null,
        allowed_domains: projDomains
          .split(',')
          .map((d) => d.trim())
          .filter(Boolean),
        environment_type: projEnv,
      });
      replaceProject(updated);
      showToast({ title: 'Project settings updated', variant: 'success' });
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to update project settings.');
    } finally {
      setBusy(false);
    }
  };

  if (loadingInit) {
    return <LoadingState title="Loading Settings" />;
  }

  return (
    <>
      <PageHeader
        title="Settings"
        description="Manage your user session, encrypted authentication profiles, environment status, and project settings."
      />

      <div className="mb-6 flex flex-wrap gap-2">
        <Button
          variant={tab === 'profile' ? 'primary' : 'secondary'}
          size="sm"
          icon={<User className="h-3.5 w-3.5" />}
          onClick={() => setTab('profile')}
        >
          User Profile
        </Button>
        <Button
          variant={tab === 'auth' ? 'primary' : 'secondary'}
          size="sm"
          icon={<KeyRound className="h-3.5 w-3.5" />}
          onClick={() => setTab('auth')}
        >
          Authentication Profiles
        </Button>
        <Button
          variant={tab === 'environment' ? 'primary' : 'secondary'}
          size="sm"
          icon={<Server className="h-3.5 w-3.5" />}
          onClick={() => setTab('environment')}
        >
          Environment Configuration
        </Button>
        <Button
          variant={tab === 'project' ? 'primary' : 'secondary'}
          size="sm"
          icon={<SettingsIcon className="h-3.5 w-3.5" />}
          onClick={() => setTab('project')}
        >
          Project Settings
        </Button>
      </div>

      {error && (
        <div
          role="alert"
          className="mb-6 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700"
        >
          {error}
        </div>
      )}

      {tab === 'profile' && (
        <Card>
          <CardHeader
            title="User Profile"
            description="The account you are signed in with."
          />
          <CardBody className="space-y-4 text-sm">
            <div>
              <span className="text-xs font-medium uppercase text-slate-500">Workspace Email</span>
              <p className="mt-1 font-medium text-slate-900">{userEmail ?? '—'}</p>
            </div>
            <p className="text-xs text-slate-500">
              Profile editing and password reset are not exposed by the current backend API.
            </p>
            <Button
              variant="danger"
              size="sm"
              icon={<LogOut className="h-3.5 w-3.5" />}
              onClick={() => {
                logout();
                navigate('/login', { replace: true });
              }}
            >
              Sign Out
            </Button>
          </CardBody>
        </Card>
      )}

      {tab === 'auth' && (
        <div className="space-y-6">
          <Card>
            <CardHeader
              title="Authentication Profiles"
              description="Encrypted frontend and backend credentials per project."
              action={
                projects.length > 0 && (
                  <div className="w-60">
                    <Select
                      aria-label="Auth Project"
                      value={selectedProjectId ? String(selectedProjectId) : ''}
                      onChange={(e) => setSelectedProjectId(Number(e.target.value))}
                      options={projects.map((p) => ({
                        value: String(p.id),
                        label: p.name,
                      }))}
                    />
                  </div>
                )
              }
            />
            <CardBody className="space-y-4">
              {projects.length === 0 ? (
                <p className="text-xs text-slate-500">Create a project first to add auth profiles.</p>
              ) : (
                activeProject && (
                  <ProjectLogins
                    project={activeProject}
                    modules={['frontend', 'backend']}
                    onProjectUpdated={replaceProject}
                  />
                )
              )}
            </CardBody>
          </Card>
        </div>
      )}

      {tab === 'environment' && (
        <Card>
          <CardHeader
            title="Environment Configuration"
            description="Live backend runtime and database status from GET /health."
          />
          <CardBody>
            <dl className="grid grid-cols-1 gap-4 text-sm sm:grid-cols-2">
              <div>
                <dt className="text-xs uppercase text-slate-500">Application Name</dt>
                <dd className="mt-1 font-medium text-slate-900">{health?.app_name ?? '—'}</dd>
              </div>
              <div>
                <dt className="text-xs uppercase text-slate-500">Backend Environment</dt>
                <dd className="mt-1">
                  <Badge tone="blue">{health?.environment ?? 'unknown'}</Badge>
                </dd>
              </div>
              <div>
                <dt className="text-xs uppercase text-slate-500">MySQL Database</dt>
                <dd className="mt-1">
                  <Badge tone={health?.database === 'connected' ? 'green' : 'red'}>
                    {health?.database ?? 'disconnected'}
                  </Badge>
                </dd>
              </div>
              <div>
                <dt className="text-xs uppercase text-slate-500">API Proxy Path</dt>
                <dd className="mt-1 font-mono text-xs text-slate-700">/api/* → FastAPI</dd>
              </div>
            </dl>
          </CardBody>
        </Card>
      )}

      {tab === 'project' && (
        <Card>
          <CardHeader
            title="Project Settings"
            description="Update target URLs, allowed domains, and environment for the selected project."
            action={
              projects.length > 0 && (
                <div className="w-60">
                  <Select
                    aria-label="Settings Project"
                    value={selectedProjectId ? String(selectedProjectId) : ''}
                    onChange={(e) => setSelectedProjectId(Number(e.target.value))}
                    options={projects.map((p) => ({
                      value: String(p.id),
                      label: p.name,
                    }))}
                  />
                </div>
              )
            }
          />
          <CardBody>
            {projects.length === 0 ? (
              <p className="text-xs text-slate-500">No projects available.</p>
            ) : (
              <form onSubmit={(e) => void handleSaveProjectSettings(e)} className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <Input label="Project Name" value={projName} onChange={(e) => setProjName(e.target.value)} />
                <Select
                  label="Environment"
                  value={projEnv}
                  onChange={(e) => setProjEnv(e.target.value as EnvironmentType)}
                  options={[
                    { value: 'staging', label: 'Staging' },
                    { value: 'qa', label: 'QA' },
                    { value: 'sandbox', label: 'Sandbox' },
                    { value: 'production', label: 'Production' },
                  ]}
                />
                <Input label="Website URL" value={projBaseUrl} onChange={(e) => setProjBaseUrl(e.target.value)} />
                <Input label="API Base URL" value={projApiUrl} onChange={(e) => setProjApiUrl(e.target.value)} />
                <Input label="Swagger URL" value={projSwaggerUrl} onChange={(e) => setProjSwaggerUrl(e.target.value)} />
                <Input label="Allowed Domains (comma-separated)" value={projDomains} onChange={(e) => setProjDomains(e.target.value)} />
                <div className="sm:col-span-2 flex justify-end">
                  <Button type="submit" loading={busy} icon={<Save className="h-4 w-4" />}>
                    Save Project Settings
                  </Button>
                </div>
              </form>
            )}
          </CardBody>
        </Card>
      )}
    </>
  );
}
