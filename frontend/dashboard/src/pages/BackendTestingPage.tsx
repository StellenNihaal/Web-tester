import { useCallback, useEffect, useMemo, useState, type ChangeEvent } from 'react';
import { Eye, FileUp, Globe, RefreshCw, Search, Server } from 'lucide-react';
import {
  captureBrowserNetwork,
  importOpenApiSpec,
  importPostmanCollection,
  listDiscoveredEndpoints,
  type DiscoveredEndpoint,
} from '../api/backendDiscovery';
import { listProjects, type Project } from '../api/projects';
import { PageHeader } from '../components/layout/PageHeader';
import { formatJobTypeLabel, useBackgroundJobs } from '../context/BackgroundJobsContext';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  DataTable,
  EmptyState,
  Input,
  LoadingState,
  Modal,
  Select,
  Textarea,
  useToast,
  type BadgeTone,
  type TableColumn,
} from '../components/ui';

function methodTone(method: string): BadgeTone {
  switch (method.toUpperCase()) {
    case 'GET':
      return 'blue';
    case 'POST':
      return 'green';
    case 'PUT':
    case 'PATCH':
      return 'amber';
    case 'DELETE':
      return 'red';
    default:
      return 'neutral';
  }
}

export function BackendTestingPage() {
  const { showToast } = useToast();
  const { activeJobs, cancelJob } = useBackgroundJobs();

  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number | null>(null);
  const [endpoints, setEndpoints] = useState<DiscoveredEndpoint[]>([]);

  const [importTab, setImportTab] = useState<'openapi' | 'postman' | 'network'>('openapi');
  const [swaggerUrl, setSwaggerUrl] = useState('');
  const [specContent, setSpecContent] = useState('');
  const [postmanContent, setPostmanContent] = useState('');
  const [networkStartUrl, setNetworkStartUrl] = useState('');

  const [search, setSearch] = useState('');
  const [methodFilter, setMethodFilter] = useState('');
  const [sourceFilter, setSourceFilter] = useState('');
  const [authFilter, setAuthFilter] = useState('');

  const [selectedEndpoint, setSelectedEndpoint] = useState<DiscoveredEndpoint | null>(null);
  const [loadingInit, setLoadingInit] = useState(true);
  const [importing, setImporting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadProjects = useCallback(async () => {
    setLoadingInit(true);
    try {
      const list = await listProjects();
      setProjects(list);
      if (list.length > 0) {
        setSelectedProjectId((prev) => prev ?? list[0].id);
        setNetworkStartUrl((prev) => prev || list[0].base_url);
        if (list[0].swagger_url) {
          setSwaggerUrl((prev) => prev || list[0].swagger_url || '');
        }
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load projects.');
    } finally {
      setLoadingInit(false);
    }
  }, []);

  const loadEndpoints = useCallback(async (projectId: number) => {
    try {
      const rows = await listDiscoveredEndpoints(projectId);
      setEndpoints(rows);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load endpoints.');
    }
  }, []);

  useEffect(() => {
    void loadProjects();
  }, [loadProjects]);

  useEffect(() => {
    if (selectedProjectId !== null) {
      const proj = projects.find((p) => p.id === selectedProjectId);
      if (proj) {
        setNetworkStartUrl(proj.base_url);
        setSwaggerUrl(proj.swagger_url ?? '');
      }
      void loadEndpoints(selectedProjectId);
    } else {
      setEndpoints([]);
    }
  }, [selectedProjectId, projects, loadEndpoints]);

  const handleFileUpload = async (
    e: ChangeEvent<HTMLInputElement>,
    target: 'openapi' | 'postman',
  ) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const text = await file.text();
    if (target === 'openapi') setSpecContent(text);
    else setPostmanContent(text);
  };

  const handleOpenApiImport = async () => {
    if (selectedProjectId === null) return;
    setError(null);
    if (!swaggerUrl.trim() && !specContent.trim()) {
      setError('Provide a Swagger/OpenAPI URL or paste/upload a JSON/YAML specification.');
      return;
    }

    setImporting(true);
    try {
      const res = await importOpenApiSpec(selectedProjectId, {
        swagger_url: swaggerUrl.trim() || undefined,
        spec_content: specContent.trim() || undefined,
      });
      showToast({
        title: 'OpenAPI import complete',
        message: `Discovered ${res.endpoints_discovered} endpoint(s).`,
        variant: 'success',
      });
      await loadEndpoints(selectedProjectId);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'OpenAPI import failed.';
      setError(msg);
      showToast({ title: 'Import failed', message: msg, variant: 'error' });
    } finally {
      setImporting(false);
    }
  };

  const handlePostmanImport = async () => {
    if (selectedProjectId === null) return;
    setError(null);
    if (!postmanContent.trim()) {
      setError('Paste or upload a Postman Collection v2.1 JSON.');
      return;
    }

    let parsed: Record<string, unknown>;
    try {
      parsed = JSON.parse(postmanContent) as Record<string, unknown>;
    } catch {
      setError('Postman collection must be valid JSON.');
      return;
    }

    setImporting(true);
    try {
      const res = await importPostmanCollection(selectedProjectId, parsed);
      showToast({
        title: 'Postman import complete',
        message: `Discovered ${res.endpoints_discovered} endpoint(s).`,
        variant: 'success',
      });
      await loadEndpoints(selectedProjectId);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Postman import failed.';
      setError(msg);
      showToast({ title: 'Import failed', message: msg, variant: 'error' });
    } finally {
      setImporting(false);
    }
  };

  const handleNetworkCapture = async () => {
    if (selectedProjectId === null) return;
    setError(null);
    setImporting(true);
    try {
      const res = await captureBrowserNetwork(selectedProjectId, {
        start_url: networkStartUrl.trim() || undefined,
        max_depth: 1,
        max_pages: 10,
        timeout_ms: 15000,
      });
      showToast({
        title: 'Network capture complete',
        message: `Captured ${res.endpoints_discovered} endpoint(s).`,
        variant: 'success',
      });
      await loadEndpoints(selectedProjectId);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Network capture failed.';
      setError(msg);
      showToast({ title: 'Capture failed', message: msg, variant: 'error' });
    } finally {
      setImporting(false);
    }
  };

  const filteredEndpoints = useMemo(() => {
    const q = search.trim().toLowerCase();
    return endpoints.filter((ep) => {
      if (methodFilter && ep.method !== methodFilter) return false;
      if (sourceFilter && ep.source !== sourceFilter) return false;
      if (authFilter === 'required' && !ep.auth_required) return false;
      if (authFilter === 'public' && ep.auth_required) return false;
      if (!q) return true;
      return (
        ep.path.toLowerCase().includes(q) ||
        ep.full_url.toLowerCase().includes(q) ||
        (ep.summary ?? '').toLowerCase().includes(q)
      );
    });
  }, [endpoints, search, methodFilter, sourceFilter, authFilter]);

  const columns: TableColumn<DiscoveredEndpoint>[] = [
    {
      key: 'method',
      header: 'Method',
      render: (ep) => <Badge tone={methodTone(ep.method)}>{ep.method}</Badge>,
    },
    {
      key: 'path',
      header: 'Endpoint URL / Path',
      render: (ep) => (
        <div>
          <div className="font-mono text-xs font-semibold text-slate-900">{ep.path}</div>
          <div className="font-mono text-[11px] text-slate-500">{ep.full_url}</div>
        </div>
      ),
    },
    {
      key: 'summary',
      header: 'Summary',
      render: (ep) => ep.summary ?? <span className="text-slate-400">—</span>,
    },
    {
      key: 'source',
      header: 'Source',
      render: (ep) => <Badge tone="neutral">{ep.source}</Badge>,
    },
    {
      key: 'auth',
      header: 'Auth',
      render: (ep) => (
        <div className="flex items-center gap-1.5">
          <Badge tone={ep.auth_required ? 'amber' : 'green'}>
            {ep.auth_required ? 'Auth Required' : 'Public'}
          </Badge>
          {ep.is_destructive && <Badge tone="red">Destructive</Badge>}
        </div>
      ),
    },
    {
      key: 'actions',
      header: 'Details',
      className: 'text-right',
      render: (ep) => (
        <Button
          variant="ghost"
          size="sm"
          icon={<Eye className="h-3.5 w-3.5" />}
          onClick={() => setSelectedEndpoint(ep)}
        >
          Inspect
        </Button>
      ),
    },
  ];

  if (loadingInit) {
    return <LoadingState title="Loading Backend API Discovery" />;
  }

  return (
    <>
      <PageHeader
        title="Backend API Discovery"
        description="Import OpenAPI JSON/YAML specs, Postman collections, or capture browser XHR/fetch requests."
        actions={
          selectedProjectId !== null && (
            <Button
              variant="secondary"
              size="sm"
              icon={<RefreshCw className="h-3.5 w-3.5" />}
              onClick={() => void loadEndpoints(selectedProjectId)}
              disabled={importing}
            >
              Reload Endpoints
            </Button>
          )
        }
      />

      {projects.length === 0 ? (
        <EmptyState
          title="No projects available"
          description="Create a project first in the Projects module before importing APIs."
          icon={<Server className="h-5 w-5" />}
        />
      ) : (
        <div className="space-y-6">
          <Card>
            <CardHeader
              title="Import & Discovery Source"
              description="Select a project and discovery method."
              action={
                <div className="w-60">
                  <Select
                    aria-label="Project"
                    value={selectedProjectId ? String(selectedProjectId) : ''}
                    onChange={(e) => setSelectedProjectId(Number(e.target.value))}
                    options={projects.map((p) => ({
                      value: String(p.id),
                      label: `${p.name} (${p.environment_type})`,
                    }))}
                  />
                </div>
              }
            />
            <CardBody className="space-y-4">
              {activeJobs
                .filter(
                  (j) =>
                    j.project_id === selectedProjectId &&
                    (j.job_type === 'backend_test_generation' || j.job_type === 'backend_execution'),
                )
                .map((job) => (
                  <div
                    key={job.id}
                    className="rounded-lg border border-blue-200 bg-blue-50 px-3.5 py-2.5 text-xs"
                  >
                    <div className="flex items-center justify-between gap-2 mb-1">
                      <span className="font-semibold text-blue-900">
                        {formatJobTypeLabel(job.job_type)} #{job.id} ({job.status}) —{' '}
                        {job.progress_percent}%
                      </span>
                      <Button variant="secondary" size="sm" onClick={() => void cancelJob(job.id)}>
                        Cancel
                      </Button>
                    </div>
                    <p className="text-blue-700">{job.current_step ?? 'Running in Celery...'}</p>
                  </div>
                ))}
              <div className="flex flex-wrap gap-2 border-b border-slate-100 pb-3">
                <Button
                  variant={importTab === 'openapi' ? 'primary' : 'secondary'}
                  size="sm"
                  onClick={() => setImportTab('openapi')}
                >
                  OpenAPI JSON / YAML
                </Button>
                <Button
                  variant={importTab === 'postman' ? 'primary' : 'secondary'}
                  size="sm"
                  onClick={() => setImportTab('postman')}
                >
                  Postman Collection
                </Button>
                <Button
                  variant={importTab === 'network' ? 'primary' : 'secondary'}
                  size="sm"
                  icon={<Globe className="h-3.5 w-3.5" />}
                  onClick={() => setImportTab('network')}
                >
                  Browser Network Capture
                </Button>
              </div>

              {error && (
                <div
                  role="alert"
                  className="rounded-lg border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs text-red-700"
                >
                  {error}
                </div>
              )}

              {importTab === 'openapi' && (
                <div className="space-y-3">
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 items-end">
                    <Input
                      label="Swagger / OpenAPI URL (Optional)"
                      placeholder="https://api.example.com/openapi.json"
                      value={swaggerUrl}
                      onChange={(e) => setSwaggerUrl(e.target.value)}
                      disabled={importing}
                    />
                    <label className="flex flex-col gap-1.5 text-xs font-medium text-slate-700">
                      <span>Upload OpenAPI JSON/YAML File</span>
                      <input
                        type="file"
                        accept=".json,.yaml,.yml"
                        onChange={(e) => void handleFileUpload(e, 'openapi')}
                        className="text-xs text-slate-600 file:mr-3 file:rounded-lg file:border file:border-slate-300 file:bg-white file:px-3 file:py-1.5 file:text-xs file:font-medium file:text-slate-700 hover:file:bg-slate-50"
                      />
                    </label>
                  </div>
                  <Textarea
                    label="OpenAPI JSON or YAML Specification"
                    rows={5}
                    placeholder="Paste OpenAPI 3.x or Swagger 2.0 JSON/YAML..."
                    value={specContent}
                    onChange={(e) => setSpecContent(e.target.value)}
                    disabled={importing}
                    className="font-mono text-xs"
                  />
                  <div className="flex justify-end">
                    <Button
                      loading={importing}
                      icon={<FileUp className="h-4 w-4" />}
                      onClick={() => void handleOpenApiImport()}
                    >
                      Import OpenAPI
                    </Button>
                  </div>
                </div>
              )}

              {importTab === 'postman' && (
                <div className="space-y-3">
                  <label className="flex flex-col gap-1.5 text-xs font-medium text-slate-700">
                    <span>Upload Postman Collection (.json)</span>
                    <input
                      type="file"
                      accept=".json"
                      onChange={(e) => void handleFileUpload(e, 'postman')}
                      className="text-xs text-slate-600 file:mr-3 file:rounded-lg file:border file:border-slate-300 file:bg-white file:px-3 file:py-1.5 file:text-xs file:font-medium file:text-slate-700 hover:file:bg-slate-50"
                    />
                  </label>
                  <Textarea
                    label="Postman Collection v2.1 JSON"
                    rows={5}
                    placeholder='{"info": {...}, "item": [...]}'
                    value={postmanContent}
                    onChange={(e) => setPostmanContent(e.target.value)}
                    disabled={importing}
                    className="font-mono text-xs"
                  />
                  <div className="flex justify-end">
                    <Button
                      loading={importing}
                      icon={<FileUp className="h-4 w-4" />}
                      onClick={() => void handlePostmanImport()}
                    >
                      Import Postman Collection
                    </Button>
                  </div>
                </div>
              )}

              {importTab === 'network' && (
                <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
                  <div className="flex-1">
                    <Input
                      label="Target Start URL"
                      placeholder="https://example.com"
                      value={networkStartUrl}
                      onChange={(e) => setNetworkStartUrl(e.target.value)}
                      disabled={importing}
                    />
                  </div>
                  <Button
                    loading={importing}
                    icon={<Globe className="h-4 w-4" />}
                    onClick={() => void handleNetworkCapture()}
                  >
                    Capture Network APIs
                  </Button>
                </div>
              )}
            </CardBody>
          </Card>

          <Card>
            <CardHeader
              title={`Discovered Endpoints (${filteredEndpoints.length})`}
              description="Search and filter API endpoints stored in MySQL."
            />
            <CardBody className="space-y-4">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-4">
                <div className="relative">
                  <Input
                    aria-label="Search endpoints"
                    placeholder="Search path or summary..."
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                    className="pl-9"
                  />
                  <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
                </div>

                <Select
                  aria-label="Filter by HTTP method"
                  value={methodFilter}
                  onChange={(e) => setMethodFilter(e.target.value)}
                  options={[
                    { value: '', label: 'All Methods' },
                    { value: 'GET', label: 'GET' },
                    { value: 'POST', label: 'POST' },
                    { value: 'PUT', label: 'PUT' },
                    { value: 'PATCH', label: 'PATCH' },
                    { value: 'DELETE', label: 'DELETE' },
                  ]}
                />

                <Select
                  aria-label="Filter by source"
                  value={sourceFilter}
                  onChange={(e) => setSourceFilter(e.target.value)}
                  options={[
                    { value: '', label: 'All Sources' },
                    { value: 'openapi', label: 'OpenAPI' },
                    { value: 'postman', label: 'Postman' },
                    { value: 'browser_network', label: 'Browser Network' },
                    { value: 'manual', label: 'Manual' },
                  ]}
                />

                <Select
                  aria-label="Filter by auth"
                  value={authFilter}
                  onChange={(e) => setAuthFilter(e.target.value)}
                  options={[
                    { value: '', label: 'All Auth States' },
                    { value: 'required', label: 'Auth Required' },
                    { value: 'public', label: 'Public' },
                  ]}
                />
              </div>

              <DataTable
                columns={columns}
                data={filteredEndpoints}
                rowKey={(ep) => ep.id}
                emptyTitle="No discovered endpoints yet"
                emptyDescription="Import an OpenAPI spec, Postman collection, or run browser network capture."
              />
            </CardBody>
          </Card>
        </div>
      )}

      <Modal
        open={Boolean(selectedEndpoint)}
        onClose={() => setSelectedEndpoint(null)}
        title={
          selectedEndpoint
            ? `${selectedEndpoint.method} ${selectedEndpoint.path}`
            : 'Endpoint Details'
        }
        description={selectedEndpoint?.full_url}
        maxWidthClass="max-w-2xl"
      >
        {selectedEndpoint && (
          <div className="space-y-4 text-xs">
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone={methodTone(selectedEndpoint.method)}>{selectedEndpoint.method}</Badge>
              <Badge tone="neutral">{selectedEndpoint.source}</Badge>
              <Badge tone={selectedEndpoint.auth_required ? 'amber' : 'green'}>
                {selectedEndpoint.auth_required ? 'Auth Required' : 'Public'}
              </Badge>
              {selectedEndpoint.is_destructive && <Badge tone="red">Destructive</Badge>}
            </div>

            {selectedEndpoint.summary && (
              <div>
                <h4 className="font-semibold text-slate-900">Summary</h4>
                <p className="mt-0.5 text-slate-600">{selectedEndpoint.summary}</p>
              </div>
            )}

            <div>
              <h4 className="font-semibold text-slate-900 mb-1">Parameters</h4>
              {(selectedEndpoint.request_schema?.parameters ?? []).length === 0 ? (
                <p className="text-slate-500">No query/path/header parameters documented.</p>
              ) : (
                <ul className="space-y-1 rounded-lg border border-slate-200 bg-slate-50 p-2.5">
                  {(selectedEndpoint.request_schema?.parameters ?? []).map((p, idx) => (
                    <li key={idx} className="font-mono text-[11px] text-slate-700">
                      <strong>{p.name}</strong> ({p.in}) {p.required ? '[required]' : '[optional]'}
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div>
              <h4 className="font-semibold text-slate-900 mb-1">Request Body Schema</h4>
              <pre className="max-h-40 overflow-auto rounded-lg border border-slate-200 bg-slate-50 p-3 font-mono text-[11px] text-slate-800">
                {JSON.stringify(selectedEndpoint.request_schema?.body ?? {}, null, 2)}
              </pre>
            </div>

            <div>
              <h4 className="font-semibold text-slate-900 mb-1">Response Schema</h4>
              <pre className="max-h-40 overflow-auto rounded-lg border border-slate-200 bg-slate-50 p-3 font-mono text-[11px] text-slate-800">
                {JSON.stringify(selectedEndpoint.response_schema ?? {}, null, 2)}
              </pre>
            </div>

            {selectedEndpoint.headers_template && (
              <div>
                <h4 className="font-semibold text-slate-900 mb-1">Headers Template</h4>
                <pre className="max-h-32 overflow-auto rounded-lg border border-slate-200 bg-slate-50 p-3 font-mono text-[11px] text-slate-800">
                  {JSON.stringify(selectedEndpoint.headers_template, null, 2)}
                </pre>
              </div>
            )}
          </div>
        )}
      </Modal>
    </>
  );
}
