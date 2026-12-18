import { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Eye, RefreshCw, StopCircle } from 'lucide-react';
import { cancelRun, listBatchResults, type BatchSummary } from '../api/executions';
import type { Project } from '../api/projects';
import { formatDateTime } from '../components/dateTime';
import { PageHeader } from '../components/layout/PageHeader';
import { testBatchName } from '../components/testing/grouping';
import { testingPath, type TestingModule } from '../components/testing/testingPaths';
import { useBackgroundJobs } from '../context/BackgroundJobsContext';
import {
  Badge,
  Button,
  DataTable,
  JobProgress,
  LoadingState,
  Notice,
  ResultBar,
  useToast,
  type TableColumn,
} from '../components/ui';

const MODULE_TEXT = {
  frontend: {
    jobType: 'frontend_execution',
  },
  backend: {
    jobType: 'backend_execution',
  },
} as const;

export interface ExecutionsPageProps {
  module: TestingModule;
  project: Project;
}

/** Step 3: one line per test batch that was run, newest first. Tests are started in step 2. */
export function ExecutionsPage({ module, project }: ExecutionsPageProps) {
  const navigate = useNavigate();
  const { showToast } = useToast();
  const { activeJobs, lastFinishedJob, cancelJob } = useBackgroundJobs();
  const projectId = project.id;
  const text = MODULE_TEXT[module];

  const [batches, setBatches] = useState<BatchSummary[]>([]);
  const [loadingInit, setLoadingInit] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadExecutionData = useCallback(async () => {
    setError(null);
    try {
      setBatches(await listBatchResults(projectId, module));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load execution data.');
    } finally {
      setLoadingInit(false);
    }
  }, [projectId, module]);

  useEffect(() => {
    void loadExecutionData();
  }, [loadExecutionData]);

  const activeJob = activeJobs.find((j) => j.project_id === projectId && j.job_type === text.jobType) ?? null;

  useEffect(() => {
    if (lastFinishedJob?.project_id === projectId && lastFinishedJob.job_type === text.jobType) {
      void loadExecutionData();
    }
  }, [lastFinishedJob, projectId, text.jobType, loadExecutionData]);

  const handleCancel = async (runIds: number[]) => {
    try {
      await Promise.all(runIds.map((id) => cancelRun(id)));
      showToast({ title: 'Test run cancelled', variant: 'info' });
      await loadExecutionData();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to cancel run.');
    }
  };

  const open = (b: BatchSummary) => navigate(testingPath(module, 'execution', { projectId, batch: b.number }));

  const batchColumns: TableColumn<BatchSummary>[] = [
    {
      key: 'number',
      header: 'Batch',
      render: (b) => (
        <button type="button" onClick={() => open(b)} className="text-left">
          <span className="block font-semibold text-slate-900 hover:text-blue-700">{testBatchName(b.number)}</span>
          <span className="text-xs text-slate-500">
            {b.tested} of {b.test_case_count} test(s) run
          </span>
        </button>
      ),
    },
    {
      key: 'status',
      header: 'Status',
      render: (b) =>
        b.active_run_ids.length > 0 ? (
          <Badge tone="blue">Running</Badge>
        ) : b.tested < b.test_case_count ? (
          <Badge tone="neutral">Partly run</Badge>
        ) : (
          <Badge tone="green">All run</Badge>
        ),
    },
    {
      key: 'summary',
      header: 'Latest results',
      render: (b) => <ResultBar passed={b.passed} failed={b.failed} blocked={b.blocked} total={b.tested} />,
    },
    {
      key: 'last_run_at',
      header: 'Last run',
      render: (b) => (
        <span className="text-xs text-slate-500">{b.last_run_at ? formatDateTime(b.last_run_at) : '—'}</span>
      ),
    },
    {
      key: 'actions',
      header: '',
      className: 'text-right',
      render: (b) => (
        <div className="inline-flex items-center gap-1">
          <Button variant="ghost" size="sm" icon={<Eye className="h-3.5 w-3.5" />} onClick={() => open(b)}>
            Details
          </Button>
          {b.active_run_ids.length > 0 && (
            <Button
              variant="ghost"
              size="sm"
              icon={<StopCircle className="h-3.5 w-3.5 text-red-600" />}
              onClick={() => void handleCancel(b.active_run_ids)}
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
        section
        title="Test Execution"
        description="One line per test batch. If a test runs again, its new result replaces the old one here. Every run stays under Reports."
        actions={
          <Button
            variant="secondary"
            size="sm"
            icon={<RefreshCw className="h-3.5 w-3.5" />}
            onClick={() => void loadExecutionData()}
          >
            Refresh
          </Button>
        }
      />

      {error && (
        <Notice tone="error" className="mb-5">
          {error}
        </Notice>
      )}

      {activeJob && (
        <JobProgress
          className="mb-5"
          label={`Test job #${activeJob.id} (${activeJob.status})`}
          percent={activeJob.progress_percent}
          step={activeJob.current_step}
          onCancel={() => void cancelJob(activeJob.id)}
        />
      )}

      <DataTable
        columns={batchColumns}
        data={batches}
        rowKey={(b) => b.number}
        emptyTitle="No tests executed yet"
        emptyDescription="Tick tests in step 2, Test Cases, and click Execute."
      />
    </>
  );
}
