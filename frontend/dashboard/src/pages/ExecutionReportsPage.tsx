import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ChevronLeft, ChevronRight, Eye, RefreshCw } from 'lucide-react';
import { listBackendRuns, listFrontendRuns } from '../api/executions';
import type { Project } from '../api/projects';
import {
  listProjectExecutionReports,
  type ExecutionReportListItem,
} from '../api/reportsApi';
import { formatDateTime, localToApiDate } from '../components/dateTime';
import { PageHeader } from '../components/layout/PageHeader';
import { runBatchLabel, statusLabel } from '../components/testing/grouping';
import { testingPath, type TestingModule } from '../components/testing/testingPaths';
import {
  Badge,
  Button,
  DataTable,
  Input,
  LoadingState,
  Notice,
  ResultBar,
  Select,
  StatStrip,
  type BadgeTone,
  type TableColumn,
} from '../components/ui';

const PAGE_SIZE = 10;

function statusTone(status: string): BadgeTone {
  switch (status) {
    case 'completed':
      return 'green';
    case 'partially_completed':
    case 'queued':
      return 'amber';
    case 'running':
      return 'blue';
    case 'failed':
      return 'red';
    default:
      return 'neutral';
  }
}

export interface ExecutionReportsPageProps {
  module: TestingModule;
  project: Project;
}

/** Step 4, execution reports: one report per run of this module. */
export function ExecutionReportsPage({ module, project }: ExecutionReportsPageProps) {
  const navigate = useNavigate();

  const projectId = project.id;
  const [reports, setReports] = useState<ExecutionReportListItem[]>([]);

  const [batchNames, setBatchNames] = useState<Record<number, string>>({});

  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [page, setPage] = useState(1);

  const [loadingInit, setLoadingInit] = useState(true);
  const [loadingReports, setLoadingReports] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refreshReports = useCallback(async () => {
    setLoadingReports(true);
    setError(null);
    try {
      const rows = await listProjectExecutionReports(projectId, {
        executionType: module,
        status: statusFilter || undefined,
        dateFrom: dateFrom ? localToApiDate(dateFrom, '00:00:00') : undefined,
        dateTo: dateTo ? localToApiDate(dateTo, '23:59:59') : undefined,
      });
      setReports(rows.sort((a, b) => b.execution_id - a.execution_id));
      setPage(1);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load execution reports.');
    } finally {
      setLoadingReports(false);
      setLoadingInit(false);
    }
  }, [projectId, module, statusFilter, dateFrom, dateTo]);

  useEffect(() => {
    void refreshReports();
  }, [refreshReports]);

  // The reports know their run, the runs know their test batch.
  useEffect(() => {
    (module === 'frontend' ? listFrontendRuns(projectId) : listBackendRuns(projectId))
      .then((runs) => setBatchNames(Object.fromEntries(runs.map((r) => [r.id, runBatchLabel(r)]))))
      .catch(() => setBatchNames({}));
  }, [module, projectId, reports]);

  const filteredReports = useMemo(() => {
    const q = search.trim().replace(/^#/, '').toLowerCase();
    return q
      ? reports.filter(
          (r) =>
            String(r.execution_id).includes(q) ||
            (batchNames[r.execution_id] ?? '').toLowerCase().includes(q),
        )
      : reports;
  }, [reports, search, batchNames]);

  const totalPages = Math.max(1, Math.ceil(filteredReports.length / PAGE_SIZE));
  const safePage = Math.min(page, totalPages);
  const paginatedReports = useMemo(() => {
    const start = (safePage - 1) * PAGE_SIZE;
    return filteredReports.slice(start, start + PAGE_SIZE);
  }, [filteredReports, safePage]);

  const columns: TableColumn<ExecutionReportListItem>[] = [
    {
      key: 'id',
      header: 'Report',
      render: (r) => (
        <div>
          <div className="font-semibold text-slate-900">{batchNames[r.execution_id] ?? 'Report'}</div>
          <div className="text-xs text-slate-500">
            <span>#{r.execution_id}</span> · {r.total_test_cases} test(s)
          </div>
        </div>
      ),
    },
    {
      key: 'results',
      header: 'Result',
      render: (r) => (
        <ResultBar
          passed={r.passed_tests}
          failed={r.failed_tests}
          blocked={r.blocked_tests}
          total={r.total_test_cases}
        />
      ),
    },
    {
      key: 'bugs',
      header: 'Confirmed bugs',
      render: (r) =>
        r.confirmed_bugs_count > 0 ? (
          <Badge tone="red">{r.confirmed_bugs_count}</Badge>
        ) : (
          <span className="text-xs text-slate-400">None</span>
        ),
    },
    {
      key: 'date',
      header: 'Started',
      render: (r) => (
        <span className="text-xs text-slate-600">
          {r.start_time ? formatDateTime(r.start_time) : '—'}
        </span>
      ),
    },
    {
      key: 'status',
      header: 'Status',
      render: (r) => (
        <Badge tone={statusTone(r.overall_status)}>{statusLabel(r.overall_status)}</Badge>
      ),
    },
    {
      key: 'actions',
      header: '',
      className: 'text-right',
      render: (r) => (
        <Button
          variant="secondary"
          size="sm"
          icon={<Eye className="h-3.5 w-3.5" />}
          onClick={() => navigate(testingPath(module, 'reports', { projectId, id: r.execution_id }))}
        >
          View Report
        </Button>
      ),
    },
  ];

  if (loadingInit) {
    return <LoadingState title="Loading Execution Reports" />;
  }

  return (
    <>
      <PageHeader
        section
        title="Execution Reports"
        description="One report for every run, newest first."
        actions={
          <Button
            variant="secondary"
            size="sm"
            loading={loadingReports}
            icon={<RefreshCw className="h-3.5 w-3.5" />}
            onClick={() => void refreshReports()}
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

      <div className="space-y-4">
        <StatStrip
          items={[
            { label: 'Reports', value: filteredReports.length },
            {
              label: 'All passed',
              value: filteredReports.filter(
                (r) => r.total_test_cases > 0 && r.passed_tests === r.total_test_cases,
              ).length,
              tone: 'green',
            },
            {
              label: 'With failed or blocked tests',
              value: filteredReports.filter((r) => r.failed_tests > 0 || r.blocked_tests > 0).length,
              tone: 'amber',
            },
            {
              label: 'Confirmed bugs',
              value: filteredReports.reduce((acc, r) => acc + r.confirmed_bugs_count, 0),
              tone: 'red',
            },
          ]}
        />

        <div className="flex flex-wrap items-end gap-3">
          <div className="min-w-48 flex-1">
            <Input
              aria-label="Search"
              placeholder="Search test batch or report number..."
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
            />
          </div>
          <div className="w-full sm:w-44">
            <Select
              aria-label="Status"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value);
                setPage(1);
              }}
              options={[
                { value: '', label: 'All Statuses' },
                { value: 'completed', label: 'Completed' },
                { value: 'partially_completed', label: 'Partially Completed' },
                { value: 'failed', label: 'Failed' },
                { value: 'running', label: 'Running' },
                { value: 'queued', label: 'Queued' },
                { value: 'cancelled', label: 'Cancelled' },
              ]}
            />
          </div>
          {(
            [
              ['From', dateFrom, setDateFrom],
              ['To', dateTo, setDateTo],
            ] as const
          ).map(([label, value, setValue]) => (
            <label key={label} className="flex items-center gap-2 text-xs font-medium text-slate-600">
              {label}
              <Input
                type="date"
                value={value}
                onChange={(e) => {
                  setValue(e.target.value);
                  setPage(1);
                }}
              />
            </label>
          ))}
        </div>

        <DataTable
          columns={columns}
          data={paginatedReports}
          rowKey={(r) => r.execution_id}
          emptyTitle="No execution reports found"
          emptyDescription="Execute tests or adjust your filters."
        />

        {filteredReports.length > PAGE_SIZE && (
          <div className="flex items-center justify-between text-xs text-slate-600">
            <span>
              Showing {(safePage - 1) * PAGE_SIZE + 1}–
              {Math.min(safePage * PAGE_SIZE, filteredReports.length)} of{' '}
              {filteredReports.length} reports
            </span>
            <div className="flex items-center gap-2">
              <Button
                variant="secondary"
                size="sm"
                disabled={safePage <= 1}
                icon={<ChevronLeft className="h-3.5 w-3.5" />}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
              >
                Previous
              </Button>
              <span className="font-mono">
                Page {safePage} / {totalPages}
              </span>
              <Button
                variant="secondary"
                size="sm"
                disabled={safePage >= totalPages}
                icon={<ChevronRight className="h-3.5 w-3.5" />}
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              >
                Next
              </Button>
            </div>
          </div>
        )}
      </div>
    </>
  );
}
