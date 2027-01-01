import { useCallback, useEffect, useMemo, useState, type ChangeEvent } from 'react';
import { ArrowRight, Eye, FileUp, Globe, KeyRound, RefreshCw, Search } from 'lucide-react';
import {
  importOpenApiSpec,
  importPostmanCollection,
  listDiscoveredEndpoints,
  type DiscoveredEndpoint,
} from '../../api/backendDiscovery';
import { enqueueApiCaptureJob } from '../../api/jobsApi';
import type { Project } from '../../api/projects';
import type { AuthProfileRecord } from '../../api/settingsApi';
import { ProjectLogins } from '../projects/ProjectLogins';
import { GenerateTests } from './GenerateTests';
import { PageHeader } from '../layout/PageHeader';
import { formatJobTypeLabel, useBackgroundJobs } from '../../context/BackgroundJobsContext';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  ChoiceTabs,
  CollapsibleCard,
  DataTable,
  Input,
  JobProgress,
  Modal,
  Notice,
  Select,
  Textarea,
  useToast,
  type BadgeTone,
  type TableColumn,
} from '../ui';

/** The rest of a long list opens with one click. */
const FIRST_ROWS = 15;

const SOURCE_NAMES: Record<string, string> = {
  openapi: 'OpenAPI',
  postman: 'Postman',
  browser_network: 'Found by the browser',
  manual: 'Added by hand',
  codebase: 'Found in the code',
};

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

export interface ApiPanelProps {
  project: Project;
  onProjectUpdated: (project: Project) => void;
  /** Shows the tests of the project. */
  onTests: () => void;
}

/** The API: its login, where its endpoints come from, and tests for them. */
export function ApiPanel({ project, onProjectUpdated, onTests }: ApiPanelProps) {
  const { showToast } = useToast();
  const { activeJobs, lastFinishedJob, trackJob, cancelJob } = useBackgroundJobs();

  const projectId = project.id;
  const [endpoints, setEndpoints] = useState<DiscoveredEndpoint[]>([]);

  const [importTab, setImportTab] = useState<'openapi' | 'postman' | 'network'>('openapi');
  const [swaggerUrl, setSwaggerUrl] = useState(project.swagger_url ?? '');
  const [specContent, setSpecContent] = useState('');
  const [postmanContent, setPostmanContent] = useState('');
  const [networkStartUrl, setNetworkStartUrl] = useState(project.base_url);

  const [search, setSearch] = useState('');
  const [methodFilter, setMethodFilter] = useState('');
  const [sourceFilter, setSourceFilter] = useState('');
  const [authFilter, setAuthFilter] = useState('');

  const [showAll, setShowAll] = useState(false);
  const [loginNames, setLoginNames] = useState<string[]>([]);
  // null until the endpoints are known: both forms open by themselves only while there are none.
  const [importOpen, setImportOpen] = useState<boolean | null>(null);
  const [loginOpen, setLoginOpen] = useState<boolean | null>(null);
  const handleProfilesChanged = useCallback((profiles: AuthProfileRecord[]) => {
    const names = profiles.filter((p) => p.module_type === 'backend').map((p) => p.name);
    setLoginNames(names);
  }, []);

  const [selectedEndpoint, setSelectedEndpoint] = useState<DiscoveredEndpoint | null>(null);
  const [importing, setImporting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadEndpoints = useCallback(async (projectId: number) => {
    try {
      const rows = await listDiscoveredEndpoints(projectId);
      setEndpoints(rows);
      setLoginOpen((prev) => prev ?? rows.length === 0);
      setImportOpen((prev) => prev ?? rows.length === 0);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load endpoints.');
    }
  }, []);

  useEffect(() => {
    void loadEndpoints(projectId);
  }, [projectId, loadEndpoints]);

  const capturing = activeJobs.some(
    (j) => j.project_id === projectId && j.job_type === 'api_capture',
  );

  useEffect(() => {
    if (lastFinishedJob?.project_id !== projectId || lastFinishedJob.job_type !== 'api_capture') {
      return;
    }
    if (lastFinishedJob.status === 'failed') {
      setError(lastFinishedJob.error_details ?? 'Network capture failed.');
    } else if (
      lastFinishedJob.status === 'completed' &&
      lastFinishedJob.result_reference?.endpoints_discovered === 0
    ) {
      setError('No APIs were found. The pages that open without a login make no API calls.');
    }
    void loadEndpoints(projectId);
  }, [lastFinishedJob, projectId, loadEndpoints]);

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
    setError(null);
    if (!swaggerUrl.trim() && !specContent.trim()) {
      setError('Provide a Swagger/OpenAPI URL or paste/upload a JSON/YAML specification.');
      return;
    }

    setImporting(true);
    try {
      const res = await importOpenApiSpec(projectId, {
        swagger_url: swaggerUrl.trim() || undefined,
        spec_content: specContent.trim() || undefined,
      });
      showToast({
        title: 'OpenAPI import complete',
        message: `Discovered ${res.endpoints_discovered} endpoint(s).`,
        variant: 'success',
      });
      await loadEndpoints(projectId);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'OpenAPI import failed.';
      setError(msg);
      showToast({ title: 'Import failed', message: msg, variant: 'error' });
    } finally {
      setImporting(false);
    }
  };

  const handlePostmanImport = async () => {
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
      const res = await importPostmanCollection(projectId, parsed);
      showToast({
        title: 'Postman import complete',
        message: `Discovered ${res.endpoints_discovered} endpoint(s).`,
        variant: 'success',
      });
      await loadEndpoints(projectId);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Postman import failed.';
      setError(msg);
      showToast({ title: 'Import failed', message: msg, variant: 'error' });
    } finally {
      setImporting(false);
    }
  };

  const handleNetworkCapture = async () => {
    setError(null);
    setImporting(true);
    try {
      const job = await enqueueApiCaptureJob(projectId, {
        start_url: networkStartUrl.trim() || undefined,
        max_depth: 1,
        max_pages: 10,
        timeout_ms: 15000,
      });
      trackJob(job);
      showToast({
        title: `API Capture Job #${job.id} queued`,
        message: 'The capture runs in the background — you can navigate away safely.',
        variant: 'info',
      });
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
      header: 'Endpoint',
      render: (ep) => (
        <div title={ep.full_url}>
          <div className="break-all font-mono text-xs font-semibold text-slate-900">{ep.path}</div>
          {ep.summary && <div className="text-xs text-slate-500">{ep.summary}</div>}
        </div>
      ),
    },
    {
      key: 'source',
      header: 'Source',
      render: (ep) => <span className="whitespace-nowrap text-xs text-slate-600">{SOURCE_NAMES[ep.source] ?? ep.source}</span>,
    },
    {
      key: 'auth',
      header: 'Access',
      render: (ep) => (
        <div className="flex items-center gap-1.5">
          <Badge tone={ep.auth_required ? 'amber' : 'green'}>
            {ep.auth_required ? 'Needs login' : 'Public'}
          </Badge>
          {ep.is_destructive && <Badge tone="red">Destructive</Badge>}
        </div>
      ),
    },
    {
      key: 'actions',
      header: '',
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

  return (
    <>
      <PageHeader
        section
        title="API"
        description="Save the login, import the API or let the browser find it, and write tests for it."
        actions={
          <>
            <Button
              variant="secondary"
              size="sm"
              icon={<RefreshCw className="h-3.5 w-3.5" />}
              onClick={() => void loadEndpoints(projectId)}
              disabled={importing}
            >
              Reload Endpoints
            </Button>
            {endpoints.length > 0 && (
              <Button
                variant="secondary"
                size="sm"
                icon={<ArrowRight className="h-3.5 w-3.5" />}
                onClick={onTests}
              >
                Test Cases
              </Button>
            )}
          </>
        }
      />

      <div className="space-y-5">
        <CollapsibleCard
          title="API login"
          icon={<KeyRound className="h-4 w-4" />}
          summary={
            loginNames.length > 0
              ? `Saved: ${loginNames.join(', ')}. API tests sign in with the newest one.`
              : 'Needed only for endpoints behind a login. Stored encrypted. API tests then sign in with it.'
          }
          open={loginOpen ?? false}
          onToggle={setLoginOpen}
        >
          <ProjectLogins
            project={project}
            modules={['backend']}
            onProjectUpdated={onProjectUpdated}
            onProfilesChanged={handleProfilesChanged}
          />
        </CollapsibleCard>

        {error && <Notice tone="error">{error}</Notice>}

        {activeJobs
          .filter(
            (j) =>
              j.project_id === projectId &&
              ['backend_execution', 'api_capture'].includes(j.job_type),
          )
          .map((job) => (
            <JobProgress
              key={job.id}
              label={`${formatJobTypeLabel(job.job_type)} #${job.id} (${job.status})`}
              percent={job.progress_percent}
              step={job.current_step}
              onCancel={() => void cancelJob(job.id)}
            />
          ))}

        <CollapsibleCard
          title="Add endpoints"
          icon={<FileUp className="h-4 w-4" />}
          summary="From an OpenAPI file, a Postman collection, or by watching the website in the browser."
          open={importOpen ?? false}
          onToggle={setImportOpen}
        >
          <div className="space-y-4">
            <ChoiceTabs
              label="Source of the endpoints"
              value={importTab}
              onChange={setImportTab}
              options={[
                { value: 'openapi', label: 'OpenAPI JSON / YAML' },
                { value: 'postman', label: 'Postman Collection' },
                { value: 'network', label: 'Browser Network Capture' },
              ]}
            />

            {importTab === 'openapi' && (
              <div className="space-y-3">
                <div className="grid grid-cols-1 gap-3 @xl:grid-cols-2 items-end">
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
              <div className="flex flex-col gap-3 @xl:flex-row @xl:items-end">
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
                  loading={importing || capturing}
                  icon={<Globe className="h-4 w-4" />}
                  onClick={() => void handleNetworkCapture()}
                >
                  {capturing ? 'Capturing...' : 'Capture Network APIs'}
                </Button>
              </div>
            )}
          </div>
        </CollapsibleCard>

        <Card>
          <CardHeader
            title={`Discovered Endpoints (${filteredEndpoints.length})`}
            description="Every address of the API that is known so far."
          />
          <CardBody className="space-y-4">
            <div className="grid grid-cols-1 gap-3 @xl:grid-cols-4">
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
                  { value: 'codebase', label: 'Source Code' },
                ]}
              />

              <Select
                aria-label="Filter by auth"
                value={authFilter}
                onChange={(e) => setAuthFilter(e.target.value)}
                options={[
                  { value: '', label: 'Public and login' },
                  { value: 'required', label: 'Needs login' },
                  { value: 'public', label: 'Public' },
                ]}
              />
            </div>

            <DataTable
              columns={columns}
              data={showAll ? filteredEndpoints : filteredEndpoints.slice(0, FIRST_ROWS)}
              rowKey={(ep) => ep.id}
              emptyTitle="No discovered endpoints yet"
              emptyDescription="Import an OpenAPI spec, Postman collection, or run browser network capture."
            />
            {filteredEndpoints.length > FIRST_ROWS && (
              <div className="text-center">
                <Button variant="secondary" size="sm" onClick={() => setShowAll(!showAll)}>
                  {showAll ? 'Show fewer' : `Show all ${filteredEndpoints.length} endpoints`}
                </Button>
              </div>
            )}
          </CardBody>
        </Card>

        <GenerateTests
          module="backend"
          projectId={projectId}
          targets={endpoints.map((ep) => ({ id: ep.id, label: `${ep.method} ${ep.path}`, description: ep.summary ?? undefined, category: '' }))}
          onTests={onTests}
        />
      </div>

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
                {selectedEndpoint.auth_required ? 'Needs login' : 'Public'}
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
