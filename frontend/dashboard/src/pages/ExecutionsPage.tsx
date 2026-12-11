import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Eye, Globe, Play, RefreshCw, Server, StopCircle } from 'lucide-react';
import { listReviewTestCases } from '../api/approvals';
import { apiRequest } from '../api/client';
import {
  cancelRun,
  listBackendRuns,
  listFrontendRuns,
  startBackendRun,
  startFrontendRun,
  type TestRunRecord,
} from '../api/executions';
import { enqueueBackendRunJob, enqueueFrontendRunJob } from '../api/jobsApi';
import { listProjects, type Project } from '../api/projects';
import type { TestCaseRecord } from '../api/testGeneration';
import { PageHeader } from '../components/layout/PageHeader';
import { useBackgroundJobs } from '../context/BackgroundJobsContext';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  Checkbox,
  DataTable,
  EmptyState,
  LoadingState,
  Select,
  useToast,
  type BadgeTone,
  type TableColumn,
} from '../components/ui';

interface AuthProfileOption {
  id: number;
  name: string;
  module_type: 'frontend' | 'backend';
  auth_type: string;
}

function runStatusTone(status: string): BadgeTone {
  switch (status) {
    case 'completed':
      return 'green';
    case 'running':
      return 'blue';
    case 'queued':
      return 'amber';
    case 'failed':
      return 'red';
    case 'cancelled':
      return 'neutral';
    default:
      return 'neutral';
  }
}

export function ExecutionsPage() {
  const navigate = useNavigate();
  const { showToast } = useToast();
  const { activeJobs, lastFinishedJob, trackJob, cancelJob } = useBackgroundJobs();

  const [projects, setProjects] = useState<Project[]>([]);
  const [envFilter, setEnvFilter] = useState('');
  const [selectedProjectId, setSelectedProjectId] = useState<number | null>(null);

  const [feApproved, setFeApproved] = useState<TestCaseRecord[]>([]);
  const [beApproved, setBeApproved] = useState<TestCaseRecord[]>([]);
  const [feAuthProfiles, setFeAuthProfiles] = useState<AuthProfileOption[]>([]);
  const [beAuthProfiles, setBeAuthProfiles] = useState<AuthProfileOption[]>([]);
  const [feRuns, setFeRuns] = useState<TestRunRecord[]>([]);
  const [beRuns, setBeRuns] = useState<TestRunRecord[]>([]);

  const [selectedFeIds, setSelectedFeIds] = useState<number[]>([]);
  const [selectedBeIds, setSelectedBeIds] = useState<number[]>([]);
  const [feAuthId, setFeAuthId] = useState('');
  const [beAuthId, setBeAuthId] = useState('');
  const [viewportPreset, setViewportPreset] = useState('fhd');
  const [confirmDestructive, setConfirmDestructive] = useState(false);
  const [asyncMode, setAsyncMode] = useState(false);

  const [loadingInit, setLoadingInit] = useState(true);
  const [runningFe, setRunningFe] = useState(false);
  const [runningBe, setRunningBe] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const filteredProjects = useMemo(
    () => (envFilter ? projects.filter((p) => p.environment_type === envFilter) : projects),
    [projects, envFilter],
  );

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

  const loadExecutionData = useCallback(async (projectId: number) => {
    setError(null);
    try {
      const [feTests, beTests, profiles, fRuns, bRuns] = await Promise.all([
        listReviewTestCases(projectId, { moduleType: 'frontend', approvalStatus: 'approved' }),
        listReviewTestCases(projectId, { moduleType: 'backend', approvalStatus: 'approved' }),
        apiRequest<AuthProfileOption[]>(`/api/v1/projects/${projectId}/auth-profiles`),
        listFrontendRuns(projectId),
        listBackendRuns(projectId),
      ]);
      setFeApproved(feTests);
      setBeApproved(beTests);
      setFeAuthProfiles(profiles.filter((p) => p.module_type === 'frontend'));
      setBeAuthProfiles(profiles.filter((p) => p.module_type === 'backend'));
      setFeRuns(fRuns);
      setBeRuns(bRuns);
      setSelectedFeIds([]);
      setSelectedBeIds([]);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load execution data.');
    }
  }, []);

  useEffect(() => {
    void loadProjects();
  }, [loadProjects]);

  useEffect(() => {
    if (selectedProjectId !== null) {
      void loadExecutionData(selectedProjectId);
    }
  }, [selectedProjectId, loadExecutionData]);

  const activeFeExecJob =
    activeJobs.find(
      (j) => j.project_id === selectedProjectId && j.job_type === 'frontend_execution',
    ) ?? null;
  const activeBeExecJob =
    activeJobs.find(
      (j) => j.project_id === selectedProjectId && j.job_type === 'backend_execution',
    ) ?? null;

  useEffect(() => {
    if (
      lastFinishedJob &&
      lastFinishedJob.project_id === selectedProjectId &&
      (lastFinishedJob.job_type === 'frontend_execution' ||
        lastFinishedJob.job_type === 'backend_execution')
    ) {
      void loadExecutionData(selectedProjectId);
    }
  }, [lastFinishedJob, selectedProjectId, loadExecutionData]);

  const handleStartFrontend = async () => {
    if (selectedProjectId === null || selectedFeIds.length === 0) return;
    setRunningFe(true);
    setError(null);
    const vp =
      viewportPreset === 'mobile'
        ? { w: 375, h: 812 }
        : viewportPreset === 'tablet'
          ? { w: 768, h: 1024 }
          : viewportPreset === 'desktop'
            ? { w: 1280, h: 720 }
            : { w: 1920, h: 1080 };
    try {
      if (asyncMode) {
        const job = await enqueueFrontendRunJob(selectedProjectId, {
          test_case_ids: selectedFeIds,
          browser: 'chromium',
          viewport_width: vp.w,
          viewport_height: vp.h,
          auth_profile_id: feAuthId ? Number(feAuthId) : null,
          confirm_destructive: confirmDestructive,
          async_mode: true,
        });
        trackJob(job);
      } else {
        const run = await startFrontendRun(selectedProjectId, {
          test_case_ids: selectedFeIds,
          browser: 'chromium',
          viewport_width: vp.w,
          viewport_height: vp.h,
          auth_profile_id: feAuthId ? Number(feAuthId) : null,
          confirm_destructive: confirmDestructive,
          async_mode: false,
        });
        showToast({
          title: `Frontend Run #${run.id} ${run.status}`,
          message: `${run.passed_tests} passed, ${run.failed_tests} failed.`,
          variant: run.failed_tests > 0 ? 'warning' : 'success',
        });
      }
      await loadExecutionData(selectedProjectId);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Frontend execution failed.';
      setError(msg);
      showToast({ title: 'Execution blocked/failed', message: msg, variant: 'error' });
    } finally {
      setRunningFe(false);
    }
  };

  const handleStartBackend = async () => {
    if (selectedProjectId === null || selectedBeIds.length === 0) return;
    setRunningBe(true);
    setError(null);
    try {
      if (asyncMode) {
        const job = await enqueueBackendRunJob(selectedProjectId, {
          test_case_ids: selectedBeIds,
          auth_profile_id: beAuthId ? Number(beAuthId) : null,
          confirm_destructive: confirmDestructive,
          async_mode: true,
        });
        trackJob(job);
      } else {
        const run = await startBackendRun(selectedProjectId, {
          test_case_ids: selectedBeIds,
          auth_profile_id: beAuthId ? Number(beAuthId) : null,
          confirm_destructive: confirmDestructive,
          async_mode: false,
        });
        showToast({
          title: `Backend Run #${run.id} ${run.status}`,
          message: `${run.passed_tests} passed, ${run.failed_tests} failed.`,
          variant: run.failed_tests > 0 ? 'warning' : 'success',
        });
      }
      await loadExecutionData(selectedProjectId);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Backend execution failed.';
      setError(msg);
      showToast({ title: 'Execution blocked/failed', message: msg, variant: 'error' });
    } finally {
      setRunningBe(false);
    }
  };

  const handleCancel = async (runId: number) => {
    if (selectedProjectId === null) return;
    try {
      await cancelRun(runId);
      showToast({ title: `Run #${runId} cancelled`, variant: 'info' });
      await loadExecutionData(selectedProjectId);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to cancel run.');
    }
  };

  const runColumns: TableColumn<TestRunRecord>[] = [
    {
      key: 'id',
      header: 'Run ID',
      render: (r) => <span className="font-mono font-semibold text-slate-900">#{r.id}</span>,
    },
    {
      key: 'status',
      header: 'Status',
      render: (r) => (
        <Badge tone={runStatusTone(r.status)}>
          {r.status === 'queued' ? 'pending (queued)' : r.status}
        </Badge>
      ),
    },
    {
      key: 'summary',
      header: 'Passed / Failed / Blocked',
      render: (r) => (
        <span className="text-xs font-medium">
          <span className="text-emerald-700">{r.passed_tests} passed</span>
          {' · '}
          <span className="text-red-700">{r.failed_tests} failed</span>
          {' · '}
          <span className="text-amber-700">{r.error_tests} error</span>
        </span>
      ),
    },
    {
      key: 'created_at',
      header: 'Created',
      render: (r) => (
        <span className="text-xs text-slate-500">
          {new Date(r.created_at).toLocaleString()}
        </span>
      ),
    },
    {
      key: 'actions',
      header: 'Actions',
      className: 'text-right',
      render: (r) => (
        <div className="inline-flex items-center gap-1">
          <Button
            variant="ghost"
            size="sm"
            icon={<Eye className="h-3.5 w-3.5" />}
            onClick={() => navigate(`/executions/${r.id}`)}
          >
            Details
          </Button>
          {(r.status === 'queued' || r.status === 'running') && (
            <Button
              variant="ghost"
              size="sm"
              icon={<StopCircle className="h-3.5 w-3.5 text-red-600" />}
              onClick={() => void handleCancel(r.id)}
            >
              Cancel
            </Button>
          )}
        </div>
      ),
    },
  ];

  if (loadingInit) {
    return <LoadingState title="Loading Test Execution" />;
  }

  return (
    <>
      <PageHeader
        title="Test Execution"
        description="Execute approved frontend and backend test cases independently using Playwright."
        actions={
          selectedProjectId !== null && (
            <Button
              variant="secondary"
              size="sm"
              icon={<RefreshCw className="h-3.5 w-3.5" />}
              onClick={() => void loadExecutionData(selectedProjectId)}
            >
              Refresh
            </Button>
          )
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

      {(activeFeExecJob || activeBeExecJob) && (
        <div className="mb-6 space-y-2">
          {[activeFeExecJob, activeBeExecJob].filter(Boolean).map((job) => (
            <div
              key={job!.id}
              className="rounded-xl border border-blue-200 bg-blue-50 px-4 py-3 text-xs"
            >
              <div className="flex items-center justify-between gap-2 mb-1.5">
                <span className="font-semibold text-blue-900">
                  {job!.job_type === 'frontend_execution' ? 'Frontend' : 'Backend'} Execution Job #
                  {job!.id} ({job!.status}) — {job!.progress_percent}%
                </span>
                <Button variant="secondary" size="sm" onClick={() => void cancelJob(job!.id)}>
                  Cancel
                </Button>
              </div>
              <div className="h-2 w-full overflow-hidden rounded-full bg-blue-100">
                <div
                  className="h-full bg-blue-600 transition-all"
                  style={{ width: `${job!.progress_percent}%` }}
                />
              </div>
              <p className="mt-1 text-blue-700">{job!.current_step ?? 'Running in Celery...'}</p>
            </div>
          ))}
        </div>
      )}

      {projects.length === 0 ? (
        <EmptyState
          title="No projects available"
          description="Create a project, generate tests, and approve them before execution."
          icon={<Play className="h-5 w-5" />}
        />
      ) : (
        <div className="space-y-8">
          <Card>
            <CardBody className="grid grid-cols-1 gap-4 sm:grid-cols-4 items-center">
              <Select
                label="Execution Environment"
                value={envFilter}
                onChange={(e) => {
                  setEnvFilter(e.target.value);
                  const next = e.target.value
                    ? projects.filter((p) => p.environment_type === e.target.value)
                    : projects;
                  if (next.length > 0) setSelectedProjectId(next[0].id);
                }}
                options={[
                  { value: '', label: 'All Environments' },
                  { value: 'staging', label: 'Staging' },
                  { value: 'qa', label: 'QA' },
                  { value: 'sandbox', label: 'Sandbox' },
                  { value: 'production', label: 'Production' },
                ]}
              />

              <Select
                label="Project"
                value={selectedProjectId ? String(selectedProjectId) : ''}
                onChange={(e) => setSelectedProjectId(Number(e.target.value))}
                options={filteredProjects.map((p) => ({
                  value: String(p.id),
                  label: `${p.name} (${p.environment_type})`,
                }))}
              />

              <Checkbox
                label="Confirm destructive"
                description="Allow approved destructive tests"
                checked={confirmDestructive}
                onChange={(e) => setConfirmDestructive(e.target.checked)}
              />

              <Checkbox
                label="Async Celery Queue"
                description="Dispatch to Redis worker"
                checked={asyncMode}
                onChange={(e) => setAsyncMode(e.target.checked)}
              />
            </CardBody>
          </Card>

          {/* 1. FRONTEND EXECUTION SECTION */}
          <Card>
            <CardHeader
              title="1. Frontend Execution (Playwright Browser)"
              description="Only approved frontend test cases are eligible for execution."
              action={<Badge tone="blue">{feApproved.length} approved</Badge>}
            />
            <CardBody className="space-y-4">
              {feApproved.length === 0 ? (
                <p className="text-xs text-slate-500">
                  No approved frontend test cases for this project. Approve tests in Approvals first.
                </p>
              ) : (
                <div className="grid grid-cols-1 gap-2 rounded-lg border border-slate-200 bg-slate-50 p-3 sm:grid-cols-2 max-h-44 overflow-y-auto">
                  {feApproved.map((tc) => (
                    <Checkbox
                      key={tc.id}
                      label={`${tc.structured_definition?.test_case_id ?? `#${tc.id}`} — ${tc.title}`}
                      description={`v${tc.version} · ${tc.target_identifier}`}
                      checked={selectedFeIds.includes(tc.id)}
                      onChange={(e) =>
                        setSelectedFeIds((prev) =>
                          e.target.checked ? [...prev, tc.id] : prev.filter((id) => id !== tc.id),
                        )
                      }
                    />
                  ))}
                </div>
              )}

              <div className="grid grid-cols-1 gap-4 sm:grid-cols-3 items-end">
                <Select
                  label="Frontend Auth Profile"
                  value={feAuthId}
                  onChange={(e) => setFeAuthId(e.target.value)}
                  options={[
                    { value: '', label: 'None' },
                    ...feAuthProfiles.map((ap) => ({ value: String(ap.id), label: ap.name })),
                  ]}
                />
                <Select
                  label="Viewport & Recording Resolution"
                  value={viewportPreset}
                  onChange={(e) => setViewportPreset(e.target.value)}
                  options={[
                    { value: 'fhd', label: 'Desktop Full HD (1920×1080)' },
                    { value: 'desktop', label: 'Desktop HD (1280×720)' },
                    { value: 'tablet', label: 'Tablet (768×1024)' },
                    { value: 'mobile', label: 'Mobile (375×812)' },
                  ]}
                />
                <Button
                  variant="primary"
                  loading={runningFe}
                  disabled={selectedFeIds.length === 0}
                  icon={<Globe className="h-4 w-4" />}
                  onClick={() => void handleStartFrontend()}
                >
                  {runningFe
                    ? 'Running Frontend Tests...'
                    : `Run Frontend (${selectedFeIds.length})`}
                </Button>
              </div>

              <DataTable
                columns={runColumns}
                data={feRuns}
                rowKey={(r) => r.id}
                emptyTitle="No frontend runs yet"
                emptyDescription="Select approved frontend tests and click Run Frontend."
              />
            </CardBody>
          </Card>

          {/* 2. BACKEND EXECUTION SECTION */}
          <Card>
            <CardHeader
              title="2. Backend API Execution (Playwright APIRequestContext)"
              description="Only approved backend test cases are eligible for execution."
              action={<Badge tone="neutral">{beApproved.length} approved</Badge>}
            />
            <CardBody className="space-y-4">
              {beApproved.length === 0 ? (
                <p className="text-xs text-slate-500">
                  No approved backend test cases for this project. Approve tests in Approvals first.
                </p>
              ) : (
                <div className="grid grid-cols-1 gap-2 rounded-lg border border-slate-200 bg-slate-50 p-3 sm:grid-cols-2 max-h-44 overflow-y-auto">
                  {beApproved.map((tc) => (
                    <Checkbox
                      key={tc.id}
                      label={`${tc.structured_definition?.test_case_id ?? `#${tc.id}`} — ${tc.title}`}
                      description={`v${tc.version} · ${tc.target_identifier}`}
                      checked={selectedBeIds.includes(tc.id)}
                      onChange={(e) =>
                        setSelectedBeIds((prev) =>
                          e.target.checked ? [...prev, tc.id] : prev.filter((id) => id !== tc.id),
                        )
                      }
                    />
                  ))}
                </div>
              )}

              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 items-end">
                <Select
                  label="Backend Auth Profile"
                  value={beAuthId}
                  onChange={(e) => setBeAuthId(e.target.value)}
                  options={[
                    { value: '', label: 'None' },
                    ...beAuthProfiles.map((ap) => ({
                      value: String(ap.id),
                      label: `${ap.name} (${ap.auth_type})`,
                    })),
                  ]}
                />
                <Button
                  variant="primary"
                  loading={runningBe}
                  disabled={selectedBeIds.length === 0}
                  icon={<Server className="h-4 w-4" />}
                  onClick={() => void handleStartBackend()}
                >
                  {runningBe
                    ? 'Running Backend Tests...'
                    : `Run Backend (${selectedBeIds.length})`}
                </Button>
              </div>

              <DataTable
                columns={runColumns}
                data={beRuns}
                rowKey={(r) => r.id}
                emptyTitle="No backend runs yet"
                emptyDescription="Select approved backend tests and click Run Backend."
              />
            </CardBody>
          </Card>
        </div>
      )}
    </>
  );
}
