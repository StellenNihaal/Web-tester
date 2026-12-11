import { useCallback, useEffect, useState } from 'react';
import {
  createBackendAuthProfile,
  createFrontendAuthProfile,
  deleteAuthProfile,
  fetchAuthProfiles,
  testAuthProfile,
  type AuthProfileItem,
  type BackendAuthType,
} from '../api/authProfiles';
import { fetchProjects, type ProjectItem } from '../api/discovery';

export function AuthProfilesPanel() {
  const [projects, setProjects] = useState<ProjectItem[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number | null>(null);
  const [profiles, setProfiles] = useState<AuthProfileItem[]>([]);
  const [activeTab, setActiveTab] = useState<'frontend' | 'backend'>('frontend');

  // Frontend form state
  const [feName, setFeName] = useState('');
  const [feLoginUrl, setFeLoginUrl] = useState('');
  const [feUsername, setFeUsername] = useState('');
  const [fePassword, setFePassword] = useState('');
  const [feUserSel, setFeUserSel] = useState('input[name="email"], input[name="username"], input[type="email"]');
  const [fePassSel, setFePassSel] = useState('input[type="password"]');
  const [feSubmitSel, setFeSubmitSel] = useState('button[type="submit"], input[type="submit"]');

  // Backend form state
  const [beName, setBeName] = useState('');
  const [beType, setBeType] = useState<BackendAuthType>('bearer');
  const [beToken, setBeToken] = useState('');
  const [beUsername, setBeUsername] = useState('');
  const [bePassword, setBePassword] = useState('');
  const [beKeyName, setBeKeyName] = useState('X-API-Key');
  const [beKeyLoc, setBeKeyLoc] = useState<'header' | 'query'>('header');
  const [beTokenUrl, setBeTokenUrl] = useState('');
  const [beClientId, setBeClientId] = useState('');
  const [beClientSecret, setBeClientSecret] = useState('');
  const [beJsonMap, setBeJsonMap] = useState('{"session_id": "value"}');

  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadProjects = useCallback(async () => {
    try {
      const list = await fetchProjects();
      setProjects(list);
      if (list.length > 0 && selectedProjectId === null) {
        setSelectedProjectId(list[0].id);
      }
    } catch {
      // Non-fatal when no projects exist
    }
  }, [selectedProjectId]);

  const loadProfiles = useCallback(async () => {
    if (selectedProjectId === null) {
      setProfiles([]);
      return;
    }
    try {
      const rows = await fetchAuthProfiles(selectedProjectId);
      setProfiles(rows);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load auth profiles');
    }
  }, [selectedProjectId]);

  useEffect(() => {
    void loadProjects();
  }, [loadProjects]);

  useEffect(() => {
    void loadProfiles();
  }, [loadProfiles]);

  const handleSaveFrontend = async () => {
    if (selectedProjectId === null) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await createFrontendAuthProfile(selectedProjectId, {
        name: feName,
        login_url: feLoginUrl,
        credentials: {
          username: feUsername,
          password: fePassword,
          username_selector: feUserSel,
          password_selector: fePassSel,
          submit_selector: feSubmitSel,
        },
      });
      setFeName('');
      setFeUsername('');
      setFePassword('');
      setMessage('Frontend authentication profile encrypted and saved.');
      await loadProfiles();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save frontend profile');
    } finally {
      setBusy(false);
    }
  };

  const handleSaveBackend = async () => {
    if (selectedProjectId === null) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      let credentials: Record<string, unknown>;
      if (beType === 'bearer') {
        credentials = { auth_type: 'bearer', token: beToken, prefix: 'Bearer' };
      } else if (beType === 'basic') {
        credentials = { auth_type: 'basic', username: beUsername, password: bePassword };
      } else if (beType === 'api_key') {
        credentials = { auth_type: 'api_key', key_name: beKeyName, api_key: beToken, location: beKeyLoc };
      } else if (beType === 'oauth2') {
        credentials = {
          auth_type: 'oauth2',
          token_url: beTokenUrl,
          client_id: beClientId,
          client_secret: beClientSecret,
          grant_type: 'client_credentials',
        };
      } else if (beType === 'cookie') {
        credentials = { auth_type: 'cookie', cookies: JSON.parse(beJsonMap) };
      } else {
        credentials = { auth_type: 'custom_headers', headers: JSON.parse(beJsonMap) };
      }

      await createBackendAuthProfile(selectedProjectId, {
        name: beName,
        credentials,
      });
      setBeName('');
      setBeToken('');
      setBePassword('');
      setBeClientSecret('');
      setMessage(`Backend (${beType}) authentication profile encrypted and saved.`);
      await loadProfiles();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save backend profile');
    } finally {
      setBusy(false);
    }
  };

  const handleTest = async (profileId: number) => {
    if (selectedProjectId === null) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const res = await testAuthProfile(selectedProjectId, profileId);
      if (res.success) {
        setMessage(res.message);
      } else {
        setError(res.message);
      }
      await loadProfiles();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Auth test failed');
    } finally {
      setBusy(false);
    }
  };

  const handleDelete = async (profileId: number) => {
    if (selectedProjectId === null) return;
    setBusy(true);
    setError(null);
    try {
      await deleteAuthProfile(selectedProjectId, profileId);
      await loadProfiles();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Delete failed');
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="endpoints-panel" aria-label="Authentication Profiles">
      <div className="endpoints-header">
        <div>
          <h2>Authentication Manager</h2>
          <p className="subtext">
            Separate encrypted Frontend (browser login) and Backend (API) authentication profiles.
          </p>
        </div>
        <div className="filters-row">
          <select
            aria-label="Auth Project"
            value={selectedProjectId ?? ''}
            onChange={(e) => setSelectedProjectId(e.target.value ? Number(e.target.value) : null)}
          >
            {projects.length === 0 ? (
              <option value="">No projects yet</option>
            ) : (
              projects.map((p) => (
                <option key={p.id} value={p.id}>
                  #{p.id} — {p.name}
                </option>
              ))
            )}
          </select>
          <button
            className={`tab-btn ${activeTab === 'frontend' ? 'active' : ''}`}
            onClick={() => setActiveTab('frontend')}
          >
            Frontend Auth
          </button>
          <button
            className={`tab-btn ${activeTab === 'backend' ? 'active' : ''}`}
            onClick={() => setActiveTab('backend')}
          >
            Backend Auth
          </button>
        </div>
      </div>

      {selectedProjectId !== null && activeTab === 'frontend' && (
        <div className="auth-form-grid">
          <input placeholder="Profile Name" value={feName} onChange={(e) => setFeName(e.target.value)} />
          <input placeholder="Login URL (https://...)" value={feLoginUrl} onChange={(e) => setFeLoginUrl(e.target.value)} />
          <input placeholder="Username / Email" value={feUsername} onChange={(e) => setFeUsername(e.target.value)} />
          <input type="password" placeholder="Password" value={fePassword} onChange={(e) => setFePassword(e.target.value)} />
          <input placeholder="Username Selector" value={feUserSel} onChange={(e) => setFeUserSel(e.target.value)} />
          <input placeholder="Password Selector" value={fePassSel} onChange={(e) => setFePassSel(e.target.value)} />
          <input placeholder="Submit Selector" value={feSubmitSel} onChange={(e) => setFeSubmitSel(e.target.value)} />
          <button className="refresh-btn" disabled={busy || !feName || !feLoginUrl} onClick={() => void handleSaveFrontend()}>
            Save Frontend Auth
          </button>
        </div>
      )}

      {selectedProjectId !== null && activeTab === 'backend' && (
        <div className="auth-form-grid">
          <input placeholder="Profile Name" value={beName} onChange={(e) => setBeName(e.target.value)} />
          <select aria-label="Backend Auth Type" value={beType} onChange={(e) => setBeType(e.target.value as BackendAuthType)}>
            <option value="bearer">Bearer Token</option>
            <option value="basic">Basic Auth</option>
            <option value="api_key">API Key</option>
            <option value="oauth2">OAuth2 (Client Credentials)</option>
            <option value="cookie">Cookie Auth</option>
            <option value="custom_headers">Custom Headers</option>
          </select>

          {(beType === 'bearer' || beType === 'api_key') && (
            <input type="password" placeholder={beType === 'bearer' ? 'Bearer Token' : 'API Key'} value={beToken} onChange={(e) => setBeToken(e.target.value)} />
          )}
          {beType === 'api_key' && (
            <>
              <input placeholder="Key Name (e.g. X-API-Key)" value={beKeyName} onChange={(e) => setBeKeyName(e.target.value)} />
              <select value={beKeyLoc} onChange={(e) => setBeKeyLoc(e.target.value as 'header' | 'query')}>
                <option value="header">Header</option>
                <option value="query">Query Param</option>
              </select>
            </>
          )}
          {beType === 'basic' && (
            <>
              <input placeholder="Username" value={beUsername} onChange={(e) => setBeUsername(e.target.value)} />
              <input type="password" placeholder="Password" value={bePassword} onChange={(e) => setBePassword(e.target.value)} />
            </>
          )}
          {beType === 'oauth2' && (
            <>
              <input placeholder="Token URL" value={beTokenUrl} onChange={(e) => setBeTokenUrl(e.target.value)} />
              <input placeholder="Client ID" value={beClientId} onChange={(e) => setBeClientId(e.target.value)} />
              <input type="password" placeholder="Client Secret" value={beClientSecret} onChange={(e) => setBeClientSecret(e.target.value)} />
            </>
          )}
          {(beType === 'cookie' || beType === 'custom_headers') && (
            <input placeholder='JSON map e.g. {"X-Tenant": "qa"}' value={beJsonMap} onChange={(e) => setBeJsonMap(e.target.value)} />
          )}
          <button className="refresh-btn" disabled={busy || !beName} onClick={() => void handleSaveBackend()}>
            Save Backend Auth
          </button>
        </div>
      )}

      {message && <div className="success-banner">{message}</div>}
      {error && (
        <div className="error-banner" role="alert">
          {error}
        </div>
      )}

      {profiles.length > 0 && (
        <div className="table-wrap">
          <table className="endpoints-table">
            <thead>
              <tr>
                <th>Name</th>
                <th>Module</th>
                <th>Type</th>
                <th>Browser State</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {profiles.map((p) => (
                <tr key={p.id}>
                  <td>{p.name}</td>
                  <td><span className="pill">{p.module_type}</span></td>
                  <td>{p.auth_type}</td>
                  <td>{p.has_storage_state ? 'Saved' : '—'}</td>
                  <td className="filters-row">
                    <button className="link-btn" onClick={() => void handleTest(p.id)}>Test</button>
                    <button className="link-btn" onClick={() => void handleDelete(p.id)}>Delete</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
