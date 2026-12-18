import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type FormEvent,
  type RefObject,
} from 'react';
import { Trash2 } from 'lucide-react';
import { updateProject, type Project } from '../../api/projects';
import {
  createBackendAuth,
  createFrontendAuth,
  deleteProjectAuthProfile,
  listProjectAuthProfiles,
  logInByHand,
  testProjectAuthProfile,
  type AuthProfileRecord,
  type BackendAuthType,
} from '../../api/settingsApi';
import {
  Badge,
  Button,
  ChoiceTabs,
  DataTable,
  Input,
  MoreOptions,
  Notice,
  Select,
  useToast,
  type TableColumn,
} from '../ui';

/** Saves a login that is typed in but not saved yet; null if nothing is typed. Throws if it is incomplete. */
export type SaveTypedLogin = () => Promise<AuthProfileRecord | null>;

interface ProjectLoginsProps {
  project: Project;
  /** Which kinds of login to show; must not be empty. */
  modules: Array<'frontend' | 'backend'>;
  onProjectUpdated: (project: Project) => void;
  /** Called with the current logins whenever they are loaded or changed. */
  onProfilesChanged?: (profiles: AuthProfileRecord[]) => void;
  /** Lets the page use a typed login without a separate click on Save. */
  saveTypedLoginRef?: RefObject<SaveTypedLogin | null>;
}

/** Add, test and delete a project's saved logins. */
export function ProjectLogins(props: ProjectLoginsProps) {
  // A new project starts with empty forms, so one project's password is never saved to another.
  return <ProjectLoginsForm key={props.project.id} {...props} />;
}

function ProjectLoginsForm({
  project,
  modules,
  onProjectUpdated,
  onProfilesChanged,
  saveTypedLoginRef,
}: ProjectLoginsProps) {
  const { showToast } = useToast();
  const [authProfiles, setAuthProfiles] = useState<AuthProfileRecord[]>([]);
  const [authModule, setAuthModule] = useState<'frontend' | 'backend' | 'automatic'>(modules[0]);
  const [testInbox, setTestInbox] = useState(project.signup_email ?? '');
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
  const [busy, setBusy] = useState(false);
  const [manualLoginId, setManualLoginId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadProfiles = useCallback(async () => {
    try {
      const list = await listProjectAuthProfiles(project.id);
      setAuthProfiles(list);
      onProfilesChanged?.(list);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load saved logins.');
    }
  }, [project.id, onProfilesChanged]);

  useEffect(() => {
    void loadProfiles();
  }, [loadProfiles]);

  const createLogin = async (): Promise<AuthProfileRecord> => {
    if (!feLoginUrl.trim() || !feUsername.trim() || !fePassword.trim()) {
      throw new Error('Login URL, username, and password are required.');
    }
    const saved = await createFrontendAuth(project.id, {
      name: feName.trim() || 'Website login',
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
    await loadProfiles();
    return saved;
  };

  // Save and Start Discovery can be pressed right after each other: that is still one login.
  const saving = useRef<Promise<AuthProfileRecord> | null>(null);
  const saveFrontendLogin = () => {
    saving.current ??= createLogin().finally(() => {
      saving.current = null;
    });
    return saving.current;
  };

  useLayoutEffect(() => {
    if (!saveTypedLoginRef) return;
    saveTypedLoginRef.current = async () =>
      feUsername.trim() || fePassword ? saveFrontendLogin() : null;
  });

  const handleSaveFrontendAuth = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await saveFrontendLogin();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save frontend auth.');
    } finally {
      setBusy(false);
    }
  };

  const handleSaveBackendAuth = async (e: FormEvent) => {
    e.preventDefault();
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

      await createBackendAuth(project.id, { name: beName.trim(), credentials });
      setBeName('');
      setBeSecret('');
      showToast({ title: 'Backend auth saved', variant: 'success' });
      await loadProfiles();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save backend auth.');
    } finally {
      setBusy(false);
    }
  };

  const handleSaveTestInbox = async (e: FormEvent) => {
    e.preventDefault();
    const inbox = testInbox.trim();
    if (inbox && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(inbox)) {
      setError('Enter a valid email address for the test inbox.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const updated = await updateProject(project.id, { signup_email: inbox || null });
      onProjectUpdated(updated);
      showToast({
        title: inbox ? 'Test inbox saved' : 'Automatic sign-up turned off',
        variant: 'success',
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save the test inbox.');
    } finally {
      setBusy(false);
    }
  };

  const handleLoginByHand = async (profileId: number) => {
    setManualLoginId(profileId);
    setError(null);
    try {
      const res = await logInByHand(project.id, profileId);
      showToast({
        title: res.success ? 'Login saved' : 'Login not saved',
        message: res.message,
        variant: res.success ? 'success' : 'error',
      });
      if (!res.success) setError(res.message);
      await loadProfiles();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The login window could not be opened.');
    } finally {
      setManualLoginId(null);
    }
  };

  const authColumns: TableColumn<AuthProfileRecord>[] = [
    { key: 'name', header: 'Name', render: (p) => p.name },
    {
      key: 'module',
      header: 'Used for',
      render: (p) => (
        <Badge tone={p.module_type === 'frontend' ? 'blue' : 'neutral'}>{p.module_type}</Badge>
      ),
    },
    { key: 'type', header: 'Kind', render: (p) => p.auth_type },
    {
      key: 'state',
      header: 'Session saved',
      render: (p) => (p.has_storage_state ? 'Yes' : 'Not yet'),
    },
    {
      key: 'actions',
      header: '',
      className: 'text-right',
      render: (p) => (
        <div className="inline-flex items-center gap-1">
          <Button
            variant="ghost"
            size="sm"
            onClick={async () => {
              try {
                const res = await testProjectAuthProfile(project.id, p.id);
                showToast({
                  title: res.success ? 'Auth Verified' : 'Auth Failed',
                  message: res.message,
                  variant: res.success ? 'success' : 'error',
                });
                await loadProfiles();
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
          {p.module_type === 'frontend' && (
            <Button
              variant="ghost"
              size="sm"
              title="For sites with a CAPTCHA or a one-time code"
              loading={manualLoginId === p.id}
              disabled={manualLoginId !== null}
              onClick={() => void handleLoginByHand(p.id)}
            >
              Log in by hand
            </Button>
          )}
          <Button
            variant="ghost"
            size="sm"
            icon={<Trash2 className="h-3.5 w-3.5 text-red-600" />}
            onClick={async () => {
              try {
                await deleteProjectAuthProfile(project.id, p.id);
                await loadProfiles();
              } catch (err) {
                setError(err instanceof Error ? err.message : 'Failed to delete the login.');
              }
            }}
          >
            Delete
          </Button>
        </div>
      ),
    },
  ];

  const savedLogins = authProfiles.filter((p) => modules.includes(p.module_type));

  return (
    <div className="space-y-4">
      {error && <Notice tone="error">{error}</Notice>}

      {manualLoginId !== null && (
        <div role="status">
          <Notice>
            A browser window is opening on the computer that runs WebTester. Log in there and complete
            the CAPTCHA or code yourself. When you see your account, close that window. You have 4
            minutes.
          </Notice>
        </div>
      )}

      {savedLogins.length > 0 && (
        <>
          <DataTable columns={authColumns} data={savedLogins} rowKey={(p) => p.id} />
          <h4 className="pt-1 text-sm font-semibold text-slate-900">Add another login</h4>
        </>
      )}
      {modules.includes('frontend') && (
        <ChoiceTabs
          label="Kind of login"
          value={authModule}
          onChange={setAuthModule}
          options={[
            { value: 'frontend', label: 'Website Login' },
            ...(modules.includes('backend')
              ? [{ value: 'backend' as const, label: 'API Login' }]
              : []),
            { value: 'automatic', label: 'Automatic Test Account' },
          ]}
        />
      )}

      {authModule === 'automatic' ? (
        <form onSubmit={(e) => void handleSaveTestInbox(e)} noValidate className="space-y-3">
          <p className="text-xs text-slate-600">
            If no frontend login is saved and the website has a sign-up form, discovery creates one
            test account with this address, logs in and reuses it. The new login then appears in the
            list below. On production sites you are asked before an account is created. Leave the
            field empty to turn this off.
          </p>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <Input
              label="Test Inbox"
              type="email"
              placeholder="qa-inbox@yourcompany.com"
              hint="Use an inbox you can open: some sites send a confirmation email."
              value={testInbox}
              onChange={(e) => setTestInbox(e.target.value)}
            />
            <div className="flex items-center">
              <Button type="submit" loading={busy}>
                Save Test Inbox
              </Button>
            </div>
          </div>
        </form>
      ) : authModule === 'frontend' ? (
        <form
          onSubmit={(e) => void handleSaveFrontendAuth(e)}
          className="grid grid-cols-1 gap-3 sm:grid-cols-2"
        >
          <Input
            label="Profile Name"
            placeholder="Website login"
            value={feName}
            onChange={(e) => setFeName(e.target.value)}
          />
          <Input
            label="Login URL"
            placeholder="https://app.example.com/login"
            value={feLoginUrl}
            onChange={(e) => setFeLoginUrl(e.target.value)}
          />
          <Input
            label="Username / Email"
            autoComplete="off"
            value={feUsername}
            onChange={(e) => setFeUsername(e.target.value)}
          />
          <Input
            label="Password"
            type="password"
            autoComplete="new-password"
            value={fePassword}
            onChange={(e) => setFePassword(e.target.value)}
          />
          <div className="sm:col-span-2">
            <MoreOptions label="The login form is not found? Set its fields yourself">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <Input
                  label="Username Selector"
                  value={feUserSel}
                  onChange={(e) => setFeUserSel(e.target.value)}
                />
                <Input
                  label="Password Selector"
                  value={fePassSel}
                  onChange={(e) => setFePassSel(e.target.value)}
                />
                <Input
                  label="Submit Selector"
                  value={feSubmitSel}
                  onChange={(e) => setFeSubmitSel(e.target.value)}
                />
              </div>
            </MoreOptions>
          </div>
          <div className="flex items-end">
            <Button type="submit" loading={busy}>
              Save Login
            </Button>
          </div>
        </form>
      ) : (
        <form
          onSubmit={(e) => void handleSaveBackendAuth(e)}
          className="grid grid-cols-1 gap-3 sm:grid-cols-2"
        >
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
            <Input
              label={beType === 'bearer' ? 'Bearer Token' : 'API Key'}
              type="password"
              autoComplete="new-password"
              value={beSecret}
              onChange={(e) => setBeSecret(e.target.value)}
            />
          )}
          {beType === 'api_key' && (
            <>
              <Input
                label="Key Name"
                value={beKeyName}
                onChange={(e) => setBeKeyName(e.target.value)}
              />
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
              <Input
                label="Username"
                value={beUsername}
                onChange={(e) => setBeUsername(e.target.value)}
              />
              <Input
                label="Password"
                type="password"
                autoComplete="new-password"
                value={beSecret}
                onChange={(e) => setBeSecret(e.target.value)}
              />
            </>
          )}
          {beType === 'oauth2' && (
            <>
              <Input
                label="Token URL"
                value={beTokenUrl}
                onChange={(e) => setBeTokenUrl(e.target.value)}
              />
              <Input
                label="Client ID"
                value={beClientId}
                onChange={(e) => setBeClientId(e.target.value)}
              />
              <Input
                label="Client Secret"
                type="password"
                autoComplete="new-password"
                value={beSecret}
                onChange={(e) => setBeSecret(e.target.value)}
              />
            </>
          )}
          {(beType === 'cookie' || beType === 'custom_headers') && (
            <Input
              label="JSON Map"
              value={beJsonMap}
              onChange={(e) => setBeJsonMap(e.target.value)}
            />
          )}
          <div className="flex items-end">
            <Button type="submit" loading={busy}>
              Save API Login
            </Button>
          </div>
        </form>
      )}
    </div>
  );
}
