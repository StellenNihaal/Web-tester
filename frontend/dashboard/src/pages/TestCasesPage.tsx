import { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { CheckSquare, Eye, Globe, ListChecks, Server, Sparkles } from 'lucide-react';
import { listDiscoveredEndpoints, type DiscoveredEndpoint } from '../api/backendDiscovery';
import { listDiscoveredPages, type DiscoveredPage } from '../api/frontendDiscovery';
import { enqueueBackendGenJob, enqueueFrontendGenJob } from '../api/jobsApi';
import { listProjects, type Project } from '../api/projects';
import {
  listProjectTestCases,
  type TestCaseRecord,
} from '../api/testGeneration';
import { useBackgroundJobs } from '../context/BackgroundJobsContext';
import { PageHeader } from '../components/layout/PageHeader';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  Checkbox,
  DataTable,
  EmptyState,
  Input,
  LoadingState,
  Modal,
  Select,
  useToast,
  type BadgeTone,
  type TableColumn,
} from '../components/ui';

function statusTone(status: string): BadgeTone {
  switch (status) {
    case 'approved':
      return 'green';
    case 'pending':
      return 'amber';
    case 'invalidated':
      return 'blue';
    case 'rejected':
      return 'red';
    default:
      return 'neutral';
  }
}

export function TestCasesPage() {
  const navigate = useNavigate();
  const { showToast } = useToast();
  const { activeJobs, lastFinishedJob, trackJob, cancelJob } = useBackgroundJobs();

  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number | null>(null);

  const [pages, setPages] = useState<DiscoveredPage[]>([]);
  const [endpoints, setEndpoints] = useState<DiscoveredEndpoint[]>([]);
  const [frontendCases, setFrontendCases] = useState<TestCaseRecord[]>([]);
  const [backendCases, setBackendCases] = useState<TestCaseRecord[]>([]);

  const [selectedRoutes, setSelectedRoutes] = useState<string[]>([]);
  const [selectedEndpoints, setSelectedEndpoints] = useState<string[]>([]);
  const [feMaxCases, setFeMaxCases] = useState('10');
  const [feFocus, setFeFocus] = useState('');
  const [beMaxCases, setBeMaxCases] = useState('10');
  const [beFocus, setBeFocus] = useState('');

  const [loadingInit, setLoadingInit] = useState(true);
  const [generatingFe, setGeneratingFe] = useState(false);
  const [generatingBe, setGeneratingBe] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [inspectingCase, setInspectingCase] = useState<TestCaseRecord | null>(null);

  const loadProjects = useCallback(async () => {
    setLoadingInit(true);
    try {
      const list = await listProjects();
      setProjects(list);
      if (list.length > 0) {
        setSelectedProjectId((prev) => prev ?? list[0].id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load projects.');
    } finally {
      setLoadingInit(false);
    }
  }, []);

  const loadProjectData = useCallback(async (projectId: number) => {
    setError(null);
    try {
      const [pPages, pEndpoints, feList, beList] = await Promise.all([
        listDiscoveredPages(projectId),
        listDiscoveredEndpoints(projectId),
        listProjectTestCases(projectId, 'frontend'),
        listProjectTestCases(projectId, 'backend'),
      ]);
      setPages(pPages);
      setEndpoints(pEndpoints);
      setFrontendCases(feList);
      setBackendCases(beList);
      setSelectedRoutes([]);
      setSelectedEndpoints([]);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load project test data.');
    }
  }, []);

  useEffect(() => {
    void loadProjects();
  }, [loadProjects]);

  useEffect(() => {
    if (selectedProjectId !== null) {
      void loadProjectData(selectedProjectId);
    }
  }, [selectedProjectId, loadProjectData]);

  const activeFeGenJob =
    activeJobs.find(
      (j) => j.project_id === selectedProjectId && j.job_type === 'frontend_test_generation',
    ) ?? null;
  const activeBeGenJob =
    activeJobs.find(
      (j) => j.project_id === selectedProjectId && j.job_type === 'backend_test_generation',
    ) ?? null;

  useEffect(() => {
    if (
      lastFinishedJob &&
      lastFinishedJob.project_id === selectedProjectId &&
      (lastFinishedJob.job_type === 'frontend_test_generation' ||
        lastFinishedJob.job_type === 'backend_test_generation')
    ) {
      if (lastFinishedJob.status === 'failed' && lastFinishedJob.error_details) {
        setError(lastFinishedJob.error_details);
      }
      void loadProjectData(selectedProjectId);
    }
  }, [lastFinishedJob, selectedProjectId, loadProjectData]);

  const handleGenerateFrontend = async () => {
    if (selectedProjectId === null) return;
    setError(null);
    setGeneratingFe(true);
    try {
      const focusParts: string[] = [];
      if (selectedRoutes.length > 0) {
        focusParts.push(`Focus on routes: ${selectedRoutes.join(', ')}`);
      }
      if (feFocus.trim()) focusParts.push(feFocus.trim());

      const job = await enqueueFrontendGenJob(selectedProjectId, {
        max_cases: Math.min(50, Math.max(1, Number(feMaxCases) || 10)),
        focus: focusParts.join(' | ') || undefined,
      });
      trackJob(job);
      showToast({
        title: `Frontend AI Job #${job.id} queued`,
        message: 'Generation runs in the background — you can navigate away safely.',
        variant: 'info',
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Frontend generation failed.';
      setError(msg);
      showToast({ title: 'Generation failed', message: msg, variant: 'error' });
    } finally {
      setGeneratingFe(false);
    }
  };

  const handleGenerateBackend = async () => {
    if (selectedProjectId === null) return;
    setError(null);
    setGeneratingBe(true);
    try {
      const focusParts: string[] = [];
      if (selectedEndpoints.length > 0) {
        focusParts.push(`Focus on endpoints: ${selectedEndpoints.join(', ')}`);
      }
      if (beFocus.trim()) focusParts.push(beFocus.trim());

      const job = await enqueueBackendGenJob(selectedProjectId, {
        max_cases: Math.min(50, Math.max(1, Number(beMaxCases) || 10)),
        focus: focusParts.join(' | ') || undefined,
      });
      trackJob(job);
      showToast({
        title: `Backend AI Job #${job.id} queued`,
        message: 'Generation runs in the background — you can navigate away safely.',
        variant: 'info',
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Backend generation failed.';
      setError(msg);
      showToast({ title: 'Generation failed', message: msg, variant: 'error' });
    } finally {
      setGeneratingBe(false);
    }
  };

  const makeColumns = (): TableColumn<TestCaseRecord>[] => [
    {
      key: 'id',
      header: 'Test Case ID',
      render: (tc) => (
        <span className="font-mono text-xs font-semibold text-slate-900">
          {tc.structured_definition?.test_case_id ?? `#${tc.id}`}
        </span>
      ),
    },
    {
      key: 'title',
      header: 'Title & Target',
      render: (tc) => (
        <div>
          <div className="font-medium text-slate-900">{tc.title}</div>
          <div className="font-mono text-xs text-slate-500">{tc.target_identifier}</div>
        </div>
      ),
    },
    {
      key: 'type',
      header: 'Type',
      render: (tc) => <Badge tone="neutral">{tc.category}</Badge>,
    },
    {
      key: 'priority',
      header: 'Priority',
      render: (tc) => (
        <Badge tone="blue">{tc.structured_definition?.priority ?? 'P2'}</Badge>
      ),
    },
    {
      key: 'status',
      header: 'Status',
      render: (tc) => (
        <Badge tone={statusTone(tc.approval_status)}>{tc.approval_status}</Badge>
      ),
    },
    {
      key: 'actions',
      header: 'Details',
      className: 'text-right',
      render: (tc) => (
        <Button
          variant="ghost"
          size="sm"
          icon={<Eye className="h-3.5 w-3.5" />}
          onClick={() => setInspectingCase(tc)}
        >
          Inspect
        </Button>
      ),
    },
  ];

  if (loadingInit) {
    return <LoadingState title="Loading AI Test Case Generation" />;
  }

  return (
    <>
      <PageHeader
        title="AI Test Case Generation"
        description="Generate structured JSON frontend and backend test cases from discovered routes and endpoints. Generated tests require review and approval before execution."
        actions={
          <div className="flex items-center gap-2">
            {projects.length > 0 && (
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
            )}
            <Button
              variant="secondary"
              size="sm"
              icon={<CheckSquare className="h-3.5 w-3.5" />}
              onClick={() => navigate('/approvals')}
            >
              Go to Approvals
            </Button>
          </div>
        }
      />

      {error && (
        <div
          role="alert"
          className="mb-6 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700"
        >
          {error}
        </div>
      )}

      {projects.length === 0 ? (
        <EmptyState
          title="No projects available"
          description="Create a project and run discovery before generating AI test cases."
          icon={<ListChecks className="h-5 w-5" />}
        />
      ) : (
        <div className="space-y-8">
          {/* SECTION 1: FRONTEND TEST GENERATION */}
          <Card>
            <CardHeader
              title="1. Frontend Test Generation"
              description="Uses discovered website pages and DOM elements to generate structured Playwright test cases."
              action={<Badge tone="blue">{pages.length} discovered page(s)</Badge>}
            />
            <CardBody className="space-y-4">
              {pages.length > 0 ? (
                <div>
                  <p className="mb-2 text-xs font-medium text-slate-700">
                    Select Discovered Pages (optional focus hint)
                  </p>
                  <div className="grid grid-cols-1 gap-2 rounded-lg border border-slate-200 bg-slate-50 p-3 sm:grid-cols-2 lg:grid-cols-3 max-h-40 overflow-y-auto">
                    {pages.map((p) => (
                      <Checkbox
                        key={p.id}
                        label={p.route_path}
                        description={p.title ?? undefined}
                        checked={selectedRoutes.includes(p.route_path)}
                        onChange={(e) =>
                          setSelectedRoutes((prev) =>
                            e.target.checked
                              ? [...prev, p.route_path]
                              : prev.filter((r) => r !== p.route_path),
                          )
                        }
                      />
                    ))}
                  </div>
                </div>
              ) : (
                <p className="text-xs text-amber-700">
                  No discovered frontend pages yet. Run Frontend Discovery first.
                </p>
              )}

              <div className="grid grid-cols-1 gap-4 sm:grid-cols-4 items-end">
                <Input
                  label="Max Test Cases (1–50)"
                  type="number"
                  min={1}
                  max={50}
                  value={feMaxCases}
                  onChange={(e) => setFeMaxCases(e.target.value)}
                  disabled={generatingFe}
                />
                <div className="sm:col-span-2">
                  <Input
                    label="Generation Focus (Optional)"
                    placeholder="e.g. login validation, navigation links, P0 critical flows"
                    value={feFocus}
                    onChange={(e) => setFeFocus(e.target.value)}
                    disabled={generatingFe}
                  />
                </div>
                <Button
                  variant="primary"
                  loading={generatingFe || Boolean(activeFeGenJob)}
                  disabled={pages.length === 0 || Boolean(activeFeGenJob)}
                  icon={<Sparkles className="h-4 w-4" />}
                  onClick={() => void handleGenerateFrontend()}
                >
                  {activeFeGenJob
                    ? `Generating (${activeFeGenJob.progress_percent}%)...`
                    : generatingFe
                      ? 'Queueing...'
                      : 'Generate Frontend Tests'}
                </Button>
              </div>

              {activeFeGenJob && (
                <div className="rounded-lg border border-blue-200 bg-blue-50 p-3.5 text-xs">
                  <div className="flex items-center justify-between gap-2 mb-1.5">
                    <span className="font-semibold text-blue-900">
                      Frontend AI Job #{activeFeGenJob.id} ({activeFeGenJob.status}) —{' '}
                      {activeFeGenJob.progress_percent}%
                    </span>
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => void cancelJob(activeFeGenJob.id)}
                    >
                      Cancel
                    </Button>
                  </div>
                  <div className="h-2 w-full overflow-hidden rounded-full bg-blue-100">
                    <div
                      className="h-full bg-blue-600 transition-all"
                      style={{ width: `${activeFeGenJob.progress_percent}%` }}
                    />
                  </div>
                  <p className="mt-1.5 text-blue-700">
                    {activeFeGenJob.current_step ?? 'Running in Celery worker...'}
                  </p>
                </div>
              )}

              {generatingFe && (
                <LoadingState
                  title="Generating Frontend Test Cases"
                  description="Calling Gemini AI and validating structured JSON against discovered routes..."
                />
              )}

              <DataTable
                columns={makeColumns()}
                data={frontendCases}
                rowKey={(tc) => tc.id}
                emptyTitle="No frontend test cases generated yet"
                emptyDescription="Select discovered pages and click Generate Frontend Tests."
              />
            </CardBody>
          </Card>

          {/* SECTION 2: BACKEND API TEST GENERATION */}
          <Card>
            <CardHeader
              title="2. Backend API Test Generation"
              description="Uses discovered OpenAPI, Postman, or browser-captured endpoints to generate structured API tests."
              action={<Badge tone="neutral">{endpoints.length} discovered endpoint(s)</Badge>}
            />
            <CardBody className="space-y-4">
              {endpoints.length > 0 ? (
                <div>
                  <p className="mb-2 text-xs font-medium text-slate-700">
                    Select Discovered API Endpoints (optional focus hint)
                  </p>
                  <div className="grid grid-cols-1 gap-2 rounded-lg border border-slate-200 bg-slate-50 p-3 sm:grid-cols-2 lg:grid-cols-3 max-h-40 overflow-y-auto">
                    {endpoints.map((ep) => {
                      const label = `${ep.method} ${ep.path}`;
                      return (
                        <Checkbox
                          key={ep.id}
                          label={label}
                          description={ep.summary ?? undefined}
                          checked={selectedEndpoints.includes(label)}
                          onChange={(e) =>
                            setSelectedEndpoints((prev) =>
                              e.target.checked
                                ? [...prev, label]
                                : prev.filter((item) => item !== label),
                            )
                          }
                        />
                      );
                    })}
                  </div>
                </div>
              ) : (
                <p className="text-xs text-amber-700">
                  No discovered API endpoints yet. Run Backend API Discovery first.
                </p>
              )}

              <div className="grid grid-cols-1 gap-4 sm:grid-cols-4 items-end">
                <Input
                  label="Max API Test Cases (1–50)"
                  type="number"
                  min={1}
                  max={50}
                  value={beMaxCases}
                  onChange={(e) => setBeMaxCases(e.target.value)}
                  disabled={generatingBe}
                />
                <div className="sm:col-span-2">
                  <Input
                    label="API Generation Focus (Optional)"
                    placeholder="e.g. auth checks, negative validation, P0 endpoints"
                    value={beFocus}
                    onChange={(e) => setBeFocus(e.target.value)}
                    disabled={generatingBe}
                  />
                </div>
                <Button
                  variant="primary"
                  loading={generatingBe || Boolean(activeBeGenJob)}
                  disabled={endpoints.length === 0 || Boolean(activeBeGenJob)}
                  icon={<Server className="h-4 w-4" />}
                  onClick={() => void handleGenerateBackend()}
                >
                  {activeBeGenJob
                    ? `Generating (${activeBeGenJob.progress_percent}%)...`
                    : generatingBe
                      ? 'Queueing...'
                      : 'Generate Backend Tests'}
                </Button>
              </div>

              {activeBeGenJob && (
                <div className="rounded-lg border border-blue-200 bg-blue-50 p-3.5 text-xs">
                  <div className="flex items-center justify-between gap-2 mb-1.5">
                    <span className="font-semibold text-blue-900">
                      Backend AI Job #{activeBeGenJob.id} ({activeBeGenJob.status}) —{' '}
                      {activeBeGenJob.progress_percent}%
                    </span>
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={() => void cancelJob(activeBeGenJob.id)}
                    >
                      Cancel
                    </Button>
                  </div>
                  <div className="h-2 w-full overflow-hidden rounded-full bg-blue-100">
                    <div
                      className="h-full bg-blue-600 transition-all"
                      style={{ width: `${activeBeGenJob.progress_percent}%` }}
                    />
                  </div>
                  <p className="mt-1.5 text-blue-700">
                    {activeBeGenJob.current_step ?? 'Running in Celery worker...'}
                  </p>
                </div>
              )}

              {generatingBe && (
                <LoadingState
                  title="Generating Backend API Test Cases"
                  description="Calling Gemini AI and validating structured JSON against discovered endpoints..."
                />
              )}

              <DataTable
                columns={makeColumns()}
                data={backendCases}
                rowKey={(tc) => tc.id}
                emptyTitle="No backend test cases generated yet"
                emptyDescription="Select discovered endpoints and click Generate Backend Tests."
              />
            </CardBody>
          </Card>
        </div>
      )}

      <Modal
        open={Boolean(inspectingCase)}
        onClose={() => setInspectingCase(null)}
        title={inspectingCase?.title ?? 'Test Case Details'}
        description={inspectingCase?.description}
        maxWidthClass="max-w-2xl"
      >
        {inspectingCase && (
          <div className="space-y-4 text-xs">
            <div className="flex flex-wrap gap-2">
              <Badge tone="neutral">
                {inspectingCase.structured_definition?.test_case_id ?? `#${inspectingCase.id}`}
              </Badge>
              <Badge tone={inspectingCase.module_type === 'frontend' ? 'blue' : 'neutral'}>
                {inspectingCase.module_type} · {inspectingCase.category}
              </Badge>
              <Badge tone="blue">
                Priority: {inspectingCase.structured_definition?.priority ?? 'P2'}
              </Badge>
              <Badge tone={statusTone(inspectingCase.approval_status)}>
                {inspectingCase.approval_status}
              </Badge>
            </div>

            <div>
              <h4 className="font-semibold text-slate-900">Preconditions</h4>
              {(inspectingCase.structured_definition?.preconditions ?? []).length === 0 ? (
                <p className="mt-0.5 text-slate-500">None specified.</p>
              ) : (
                <ul className="mt-1 list-disc pl-4 text-slate-700">
                  {(inspectingCase.structured_definition?.preconditions ?? []).map((pre, i) => (
                    <li key={i}>{pre}</li>
                  ))}
                </ul>
              )}
            </div>

            <div>
              <h4 className="font-semibold text-slate-900 mb-1">
                {inspectingCase.module_type === 'frontend' ? 'Test Steps' : 'Request & Assertions'}
              </h4>
              <pre className="max-h-56 overflow-auto rounded-lg border border-slate-200 bg-slate-50 p-3 font-mono text-[11px] text-slate-800">
                {JSON.stringify(
                  inspectingCase.module_type === 'frontend'
                    ? inspectingCase.structured_definition?.steps ?? []
                    : {
                        request: inspectingCase.structured_definition?.request,
                        assertions: inspectingCase.structured_definition?.assertions,
                      },
                  null,
                  2,
                )}
              </pre>
            </div>

            <div>
              <h4 className="font-semibold text-slate-900">Expected Result</h4>
              <p className="mt-0.5 text-slate-700">{inspectingCase.expected_result}</p>
            </div>

            <div className="flex items-center justify-end gap-2 border-t border-slate-100 pt-3">
              <Button variant="secondary" size="sm" onClick={() => setInspectingCase(null)}>
                Close
              </Button>
              <Button
                variant="primary"
                size="sm"
                icon={<Globe className="h-3.5 w-3.5" />}
                onClick={() => {
                  setInspectingCase(null);
                  navigate('/approvals');
                }}
              >
                Review in Approvals
              </Button>
            </div>
          </div>
        )}
      </Modal>
    </>
  );
}
