import { Fragment, useCallback, useEffect, useState } from 'react';
import {
  fetchDiscoveredEndpoints,
  fetchProjects,
  importOpenApiSpec,
  importPostmanCollection,
  type DiscoveredEndpoint,
  type ProjectItem,
} from '../api/discovery';

export function DiscoveredEndpointsPanel() {
  const [projects, setProjects] = useState<ProjectItem[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number | null>(null);
  const [endpoints, setEndpoints] = useState<DiscoveredEndpoint[]>([]);
  const [methodFilter, setMethodFilter] = useState<string>('');
  const [sourceFilter, setSourceFilter] = useState<string>('');
  const [expandedId, setExpandedId] = useState<number | null>(null);

  const [specInput, setSpecInput] = useState<string>('');
  const [importMode, setImportMode] = useState<'openapi' | 'postman'>('openapi');
  const [busy, setBusy] = useState<boolean>(false);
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
      // Non-fatal if no projects exist yet
    }
  }, [selectedProjectId]);

  const loadEndpoints = useCallback(async () => {
    if (selectedProjectId === null) {
      setEndpoints([]);
      return;
    }
    try {
      const rows = await fetchDiscoveredEndpoints(
        selectedProjectId,
        methodFilter || undefined,
        sourceFilter || undefined,
      );
      setEndpoints(rows);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load endpoints');
    }
  }, [selectedProjectId, methodFilter, sourceFilter]);

  useEffect(() => {
    void loadProjects();
  }, [loadProjects]);

  useEffect(() => {
    void loadEndpoints();
  }, [loadEndpoints]);

  const handleImport = async () => {
    if (selectedProjectId === null || !specInput.trim()) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      if (importMode === 'openapi') {
        const trimmed = specInput.trim();
        const payload = trimmed.startsWith('http://') || trimmed.startsWith('https://')
          ? { swagger_url: trimmed }
          : { spec_content: trimmed };
        const result = await importOpenApiSpec(selectedProjectId, payload);
        setMessage(`Imported ${result.endpoints_discovered} endpoint(s) from OpenAPI.`);
      } else {
        const parsed = JSON.parse(specInput) as Record<string, unknown>;
        const result = await importPostmanCollection(selectedProjectId, parsed);
        setMessage(`Imported ${result.endpoints_discovered} endpoint(s) from Postman.`);
      }
      await loadEndpoints();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Import failed');
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="endpoints-panel" aria-label="Discovered API Endpoints">
      <div className="endpoints-header">
        <div>
          <h2>Discovered API Endpoints</h2>
          <p className="subtext">
            Inspect endpoints discovered via OpenAPI, Postman collections, or Playwright browser network capture.
          </p>
        </div>
        <div className="filters-row">
          <select
            aria-label="Project"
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

          <select
            aria-label="Filter by method"
            value={methodFilter}
            onChange={(e) => setMethodFilter(e.target.value)}
          >
            <option value="">All Methods</option>
            <option value="GET">GET</option>
            <option value="POST">POST</option>
            <option value="PUT">PUT</option>
            <option value="PATCH">PATCH</option>
            <option value="DELETE">DELETE</option>
          </select>

          <select
            aria-label="Filter by source"
            value={sourceFilter}
            onChange={(e) => setSourceFilter(e.target.value)}
          >
            <option value="">All Sources</option>
            <option value="openapi">OpenAPI</option>
            <option value="postman">Postman</option>
            <option value="browser_network">Browser Network</option>
            <option value="manual">Manual</option>
          </select>
        </div>
      </div>

      {selectedProjectId !== null && (
        <div className="import-box">
          <div className="import-controls">
            <select
              aria-label="Import type"
              value={importMode}
              onChange={(e) => setImportMode(e.target.value as 'openapi' | 'postman')}
            >
              <option value="openapi">OpenAPI (URL, JSON, or YAML)</option>
              <option value="postman">Postman Collection (JSON)</option>
            </select>
            <button
              className="refresh-btn"
              onClick={() => void handleImport()}
              disabled={busy || !specInput.trim()}
            >
              {busy ? 'Importing...' : 'Import Endpoints'}
            </button>
          </div>
          <textarea
            aria-label="Specification input"
            rows={4}
            placeholder={
              importMode === 'openapi'
                ? 'Paste Swagger/OpenAPI URL (https://...) or JSON/YAML spec...'
                : 'Paste Postman Collection v2.1 JSON...'
            }
            value={specInput}
            onChange={(e) => setSpecInput(e.target.value)}
          />
        </div>
      )}

      {message && <div className="success-banner">{message}</div>}
      {error && (
        <div className="error-banner" role="alert">
          {error}
        </div>
      )}

      {endpoints.length === 0 ? (
        <p className="empty-state">No discovered endpoints for the selected project/filter.</p>
      ) : (
        <div className="table-wrap">
          <table className="endpoints-table">
            <thead>
              <tr>
                <th>Method</th>
                <th>Path</th>
                <th>Source</th>
                <th>Auth</th>
                <th>Summary</th>
                <th>Schemas</th>
              </tr>
            </thead>
            <tbody>
              {endpoints.map((ep) => (
                <Fragment key={ep.id}>
                  <tr>
                    <td>
                      <span className={`method-badge method-${ep.method.toLowerCase()}`}>
                        {ep.method}
                      </span>
                    </td>
                    <td className="mono">{ep.path}</td>
                    <td>
                      <span className="pill">{ep.source}</span>
                    </td>
                    <td>{ep.auth_required ? 'Required' : 'Public'}</td>
                    <td>{ep.summary ?? '—'}</td>
                    <td>
                      <button
                        className="link-btn"
                        onClick={() => setExpandedId(expandedId === ep.id ? null : ep.id)}
                      >
                        {expandedId === ep.id ? 'Hide' : 'Inspect'}
                      </button>
                    </td>
                  </tr>
                  {expandedId === ep.id && (
                    <tr key={`${ep.id}-details`} className="details-row">
                      <td colSpan={6}>
                        <div className="schema-grid">
                          <div>
                            <strong>Request Schema</strong>
                            <pre>{JSON.stringify(ep.request_schema ?? {}, null, 2)}</pre>
                          </div>
                          <div>
                            <strong>Response Schema</strong>
                            <pre>{JSON.stringify(ep.response_schema ?? {}, null, 2)}</pre>
                          </div>
                        </div>
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
