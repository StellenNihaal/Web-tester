import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { KeyRound, LogOut, Save, Server, Settings as SettingsIcon, Trash2, User } from 'lucide-react';
import { fetchHealthStatus, type HealthStatus } from '../api/health';
import {
  listProjects,
  updateProject,
  type EnvironmentType,
  type Project,
} from '../api/projects';
import {
  createBackendAuth,
  createFrontendAuth,
  deleteProjectAuthProfile,
  listProjectAuthProfiles,
  testProjectAuthProfile,
  type AuthProfileRecord,
  type BackendAuthType,
} from '../api/settingsApi';
import { useAuth } from '../auth/AuthContext';
import { PageHeader } from '../components/layout/PageHeader';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  DataTable,
  Input,
  LoadingState,
  Select,
  useToast,
  type TableColumn,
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
  const [authProfiles, setAuthProfiles] = useState<AuthProfileRecord[]>([]);

  // Auth Profile form state
  const [authModule, setAuthModule] = useState<'frontend' | 'backend'>('frontend');
  const [feName, setFeName] = useState('');
  const [feLoginUrl, setFeLoginUrl] = useState('');
  const [feUsername, setFeUsername] = useState('');
  const [fePassword, setFePassword] = useState('');
  const [feUserSel, setFeUserSel] = useState('input[name="email"], input[type="email"]');
  const [fePassSel, setFePassSel] = useState('input[type="password"]');
  const [feSubmitSel, setFeSubmitSel] = useState('button[type="submit"]');

  const [beName, setBeName] = useState('');
  const [beType, setBeType] = useState<BackendAuthType>('bearer');
  const [beSecret, setBeSecret] = useState('');
  const [beUsername, setBeUsername] = useState('');
  const [beKeyName, setBeKeyName] = useState('X-API-Key');
  const [beKeyLoc, setBeKeyLoc] = useState<'header' | 'query'>('header');
  const [beTokenUrl, setBeTokenUrl] = useState('');
  const [beClientId, setBeClientId] = useState('');
  const [beJsonMap, setBeJsonMap] = useState('{"X-Custom": "value"}');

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

  const loadProjectScoped = useCallback(
    async (projectId: number) => {
      const proj = projects.find((p) => p.id === projectId);
      if (proj) {
        setProjName(proj.name);
        setProjBaseUrl(proj.base_url);
        setProjApiUrl(proj.api_base_url ?? '');
        setProjSwaggerUrl(proj.swagger_url ?? '');
        setProjDomains(proj.allowed_domains.join(', '));
        setProjEnv(proj.environment_type);
      }
      try {
        const list = await listProjectAuthProfiles(projectId);
        setAuthProfiles(list);
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Failed to load auth profiles.');
      }
    },
    [projects],
  );

  useEffect(() => {
    void loadInit();
  }, [loadInit]);

  useEffect(() => {
    if (selectedProjectId !== null) {
      void loadProjectScoped(selectedProjectId);
    }
  }, [selectedProjectId, loadProjectScoped]);

  const handleSaveFrontendAuth = async (e: FormEvent) => {
    e.preventDefault();
    if (selectedProjectId === null) return;
    if (!feName.trim() || !feLoginUrl.trim() || !feUsername.trim() || !fePassword.trim()) {
      setError('Profile name, Login URL, username, and password are required.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await createFrontendAuth(selectedProjectId, {
        name: feName.trim(),
        login_url: feLoginUrl.trim(),
        credentials: {
          username: feUsername.trim(),
          password: fePassword,
          username_selector: feUserSel,
          password_selector: fePassSel,
          submit_selector: feSubmitSel,
        },
      });
      setFeName('');
      setFeUsername('');
      setFePassword('');
      showToast({ title: 'Frontend auth saved', variant: 'success' });
      await loadProjectScoped(selectedProjectId);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save frontend auth.');
    } finally {
      setBusy(false);
    }
  };

  const handleSaveBackendAuth = async (e: FormEvent) => {
    e.preventDefault();
    if (selectedProjectId === null) return;
    if (!beName.trim()) {
      setError('Profile name is required.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      let credentials: Record<string, unknown>;
      if (beType === 'bearer') {
        credentials = { auth_type: 'bearer', token: beSecret, prefix: 'Bearer' };
      } else if (beType === 'basic') {
        credentials = { auth_type: 'basic', username: beUsername, password: beSecret };
      } else if (beType === 'api_key') {
        credentials = {
          auth_type: 'api_key',
          key_name: beKeyName,
          api_key: beSecret,
          location: beKeyLoc,
        };
      } else if (beType === 'oauth2') {
        credentials = {
          auth_type: 'oauth2',
          token_url: beTokenUrl,
          client_id: beClientId,
          client_secret: beSecret,
          grant_type: 'client_credentials',
        };
      } else if (beType === 'cookie') {
        credentials = { auth_type: 'cookie', cookies: JSON.parse(beJsonMap) };
      } else {
        credentials = { auth_type: 'custom_headers', headers: JSON.parse(beJsonMap) };
      }

      await createBackendAuth(selectedProjectId, { name: beName.trim(), credentials });
      setBeName('');
      setBeSecret('');
      showToast({ title: 'Backend auth saved', variant: 'success' });
      await loadProjectScoped(selectedProjectId);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save backend auth.');
    } finally {
      setBusy(false);
    }
  };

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
      setProjects((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
      showToast({ title: 'Project settings updated', variant: 'success' });
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to update project settings.');
    } finally {
      setBusy(false);
    }
  };

  const authColumns: TableColumn<AuthProfileRecord>[] = [
    { key: 'name', header: 'Profile Name', render: (p) => p.name },
    {
      key: 'module',
      header: 'Module',
      render: (p) => (
        <Badge tone={p.module_type === 'frontend' ? 'blue' : 'neutral'}>
          {p.module_type}
        </Badge>
      ),
    },
    { key: 'type', header: 'Auth Type', render: (p) => p.auth_type },
    {
      key: 'state',
      header: 'Browser State',
      render: (p) => (p.has_storage_state ? 'Saved' : '—'),
    },
    {
      key: 'actions',
      header: 'Actions',
      className: 'text-right',
      render: (p) => (
        <div className="inline-flex items-center gap-1">
          <Button
            variant="ghost"
            size="sm"
            onClick={async () => {
              if (selectedProjectId === null) return;
              try {
                const res = await testProjectAuthProfile(selectedProjectId, p.id);
                showToast({
                  title: res.success ? 'Auth Verified' : 'Auth Failed',
                  message: res.message,
                  variant: res.success ? 'success' : 'error',
                });
              } catch (err) {
                showToast({
                  title: 'Test failed',
                  message: err instanceof Error ? err.message : 'Auth test failed.',
                  variant: 'error',
                });
              }
            }}
          >
            Test
          </Button>
          <Button
            variant="ghost"
            size="sm"
            icon={<Trash2 className="h-3.5 w-3.5 text-red-600" />}
            onClick={async () => {
              if (selectedProjectId === null) return;
              await deleteProjectAuthProfile(selectedProjectId, p.id);
              await loadProjectScoped(selectedProjectId);
            }}
          >
            Delete
          </Button>
        </div>
      ),
    },
  ];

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
            description="Current workspace session authenticated via X-User-Email."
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
                <>
                  <div className="flex gap-2">
                    <Button
                      variant={authModule === 'frontend' ? 'primary' : 'secondary'}
                      size="sm"
                      onClick={() => setAuthModule('frontend')}
                    >
                      Frontend Login Profile
                    </Button>
                    <Button
                      variant={authModule === 'backend' ? 'primary' : 'secondary'}
                      size="sm"
                      onClick={() => setAuthModule('backend')}
                    >
                      Backend API Profile
                    </Button>
                  </div>

                  {authModule === 'frontend' ? (
                    <form onSubmit={(e) => void handleSaveFrontendAuth(e)} className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                      <Input label="Profile Name" value={feName} onChange={(e) => setFeName(e.target.value)} />
                      <Input label="Login URL" placeholder="https://app.example.com/login" value={feLoginUrl} onChange={(e) => setFeLoginUrl(e.target.value)} />
                      <Input label="Username / Email" value={feUsername} onChange={(e) => setFeUsername(e.target.value)} />
                      <Input label="Password" type="password" value={fePassword} onChange={(e) => setFePassword(e.target.value)} />
                      <Input label="Username Selector" value={feUserSel} onChange={(e) => setFeUserSel(e.target.value)} />
                      <Input label="Password Selector" value={fePassSel} onChange={(e) => setFePassSel(e.target.value)} />
                      <Input label="Submit Selector" value={feSubmitSel} onChange={(e) => setFeSubmitSel(e.target.value)} />
                      <div className="flex items-end">
                        <Button type="submit" loading={busy}>Save Frontend Profile</Button>
                      </div>
                    </form>
                  ) : (
                    <form onSubmit={(e) => void handleSaveBackendAuth(e)} className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                      <Input label="Profile Name" value={beName} onChange={(e) => setBeName(e.target.value)} />
                      <Select
                        label="Auth Type"
                        value={beType}
                        onChange={(e) => setBeType(e.target.value as BackendAuthType)}
                        options={[
                          { value: 'bearer', label: 'Bearer Token' },
                          { value: 'basic', label: 'Basic Auth' },
                          { value: 'api_key', label: 'API Key' },
                          { value: 'oauth2', label: 'OAuth2 (Client Credentials)' },
                          { value: 'cookie', label: 'Cookie Auth' },
                          { value: 'custom_headers', label: 'Custom Headers' },
                        ]}
                      />
                      {(beType === 'bearer' || beType === 'api_key') && (
                        <Input label={beType === 'bearer' ? 'Bearer Token' : 'API Key'} type="password" value={beSecret} onChange={(e) => setBeSecret(e.target.value)} />
                      )}
                      {beType === 'api_key' && (
                        <>
                          <Input label="Key Name" value={beKeyName} onChange={(e) => setBeKeyName(e.target.value)} />
                          <Select
                            label="Location"
                            value={beKeyLoc}
                            onChange={(e) => setBeKeyLoc(e.target.value as 'header' | 'query')}
                            options={[
                              { value: 'header', label: 'Header' },
                              { value: 'query', label: 'Query Param' },
                            ]}
                          />
                        </>
                      )}
                      {beType === 'basic' && (
                        <>
                          <Input label="Username" value={beUsername} onChange={(e) => setBeUsername(e.target.value)} />
                          <Input label="Password" type="password" value={beSecret} onChange={(e) => setBeSecret(e.target.value)} />
                        </>
                      )}
                      {beType === 'oauth2' && (
                        <>
                          <Input label="Token URL" value={beTokenUrl} onChange={(e) => setBeTokenUrl(e.target.value)} />
                          <Input label="Client ID" value={beClientId} onChange={(e) => setBeClientId(e.target.value)} />
                          <Input label="Client Secret" type="password" value={beSecret} onChange={(e) => setBeSecret(e.target.value)} />
                        </>
                      )}
                      {(beType === 'cookie' || beType === 'custom_headers') && (
                        <Input label="JSON Map" value={beJsonMap} onChange={(e) => setBeJsonMap(e.target.value)} />
                      )}
                      <div className="flex items-end">
                        <Button type="submit" loading={busy}>Save Backend Profile</Button>
                      </div>
                    </form>
                  )}

                  <DataTable
                    columns={authColumns}
                    data={authProfiles}
                    rowKey={(p) => p.id}
                    emptyTitle="No auth profiles configured"
                    emptyDescription="Add a frontend or backend authentication profile above."
                  />
                </>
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
