import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { BarChart3, ChevronLeft, ChevronRight, Eye, RefreshCw } from 'lucide-react';
import { listProjects, type Project } from '../api/projects';
import {
  listProjectExecutionReports,
  type ExecutionReportListItem,
} from '../api/reportsApi';
import { PageHeader } from '../components/layout/PageHeader';
import {
  Badge,
  Button,
  Card,
  CardBody,
  DataTable,
  EmptyState,
  Input,
  LoadingState,
  Select,
  StatCard,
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

export function ExecutionReportsPage() {
  const navigate = useNavigate();

  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedProjectFilter, setSelectedProjectFilter] = useState<string>('all');
  const [reports, setReports] = useState<ExecutionReportListItem[]>([]);

  const [search, setSearch] = useState('');
  const [typeFilter, setTypeFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [page, setPage] = useState(1);

  const [loadingInit, setLoadingInit] = useState(true);
  const [loadingReports, setLoadingReports] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const projectById = useMemo(() => {
    const map = new Map<number, Project>();
    for (const p of projects) map.set(p.id, p);
    return map;
  }, [projects]);

  const loadProjectsAndReports = useCallback(async () => {
    setLoadingInit(true);
    setError(null);
    try {
      const projectList = await listProjects();
      setProjects(projectList);
      if (projectList.length === 0) {
        setReports([]);
        return;
      }
      const batches = await Promise.all(
        projectList.map((p) => listProjectExecutionReports(p.id)),
      );
      const merged = batches
        .flat()
        .sort((a, b) => b.execution_id - a.execution_id);
      setReports(merged);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load execution reports.');
    } finally {
      setLoadingInit(false);
    }
  }, []);

  const refreshReports = useCallback(async () => {
    if (projects.length === 0) return;
    setLoadingReports(true);
    setError(null);
    try {
      const targetProjects =
        selectedProjectFilter === 'all'
          ? projects
          : projects.filter((p) => String(p.id) === selectedProjectFilter);
      const filters = {
        status: statusFilter || undefined,
        executionType: typeFilter || undefined,
        dateFrom: dateFrom ? `${dateFrom}T00:00:00` : undefined,
        dateTo: dateTo ? `${dateTo}T23:59:59` : undefined,
      };
      const batches = await Promise.all(
        targetProjects.map((p) => listProjectExecutionReports(p.id, filters)),
      );
      const merged = batches
        .flat()
        .sort((a, b) => b.execution_id - a.execution_id);
      setReports(merged);
      setPage(1);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to filter execution reports.');
    } finally {
      setLoadingReports(false);
    }
  }, [projects, selectedProjectFilter, statusFilter, typeFilter, dateFrom, dateTo]);

  useEffect(() => {
    void loadProjectsAndReports();
  }, [loadProjectsAndReports]);

  useEffect(() => {
    if (!loadingInit && projects.length > 0) {
      void refreshReports();
    }
  }, [loadingInit, projects.length, refreshReports]);

  const filteredReports = useMemo(() => {
    const q = search.trim().toLowerCase();
    return reports.filter((r) => {
      if (selectedProjectFilter !== 'all' && String(r.project_id) !== selectedProjectFilter) {
        return false;
      }
      if (!q) return true;
      const projUrl = projectById.get(r.project_id)?.base_url ?? '';
      return (
        String(r.execution_id).includes(q) ||
        r.project_name.toLowerCase().includes(q) ||
        projUrl.toLowerCase().includes(q)
      );
    });
  }, [reports, selectedProjectFilter, search, projectById]);

  const totalPages = Math.max(1, Math.ceil(filteredReports.length / PAGE_SIZE));
  const safePage = Math.min(page, totalPages);
  const paginatedReports = useMemo(() => {
    const start = (safePage - 1) * PAGE_SIZE;
    return filteredReports.slice(start, start + PAGE_SIZE);
  }, [filteredReports, safePage]);

  const columns: TableColumn<ExecutionReportListItem>[] = [
    {
      key: 'id',
      header: 'Report ID',
      render: (r) => (
        <span className="font-mono text-xs font-semibold text-slate-900">
          #{r.execution_id}
        </span>
      ),
    },
    {
      key: 'project',
      header: 'Project',
      render: (r) => <span className="font-medium text-slate-900">{r.project_name}</span>,
    },
    {
      key: 'url',
      header: 'Website URL',
      render: (r) => (
        <span className="font-mono text-xs text-slate-600">
          {projectById.get(r.project_id)?.base_url ?? '—'}
        </span>
      ),
    },
    {
      key: 'type',
      header: 'Type',
      render: (r) => (
        <Badge tone={r.execution_type === 'frontend' ? 'blue' : 'neutral'}>
          {r.execution_type}
        </Badge>
      ),
    },
    {
      key: 'date',
      header: 'Execution Date',
      render: (r) => (
        <span className="text-xs text-slate-600">
          {r.start_time ? new Date(r.start_time).toLocaleString() : '—'}
        </span>
      ),
    },
    {
      key: 'total',
      header: 'Total',
      render: (r) => <span className="font-mono text-xs">{r.total_test_cases}</span>,
    },
    {
      key: 'passed',
      header: 'Passed',
      render: (r) => (
        <span className="font-mono text-xs font-semibold text-emerald-700">
          {r.passed_tests}
        </span>
      ),
    },
    {
      key: 'failed',
      header: 'Failed',
      render: (r) => (
        <span className="font-mono text-xs font-semibold text-red-700">
          {r.failed_tests}
        </span>
      ),
    },
    {
      key: 'status',
      header: 'Overall Status',
      render: (r) => (
        <Badge tone={statusTone(r.overall_status)}>{r.overall_status}</Badge>
      ),
    },
    {
      key: 'actions',
      header: 'Actions',
      render: (r) => (
        <Button
          variant="secondary"
          size="sm"
          icon={<Eye className="h-3.5 w-3.5" />}
          onClick={() => navigate(`/execution-reports/${r.execution_id}`)}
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
        title="Execution Reports"
        description="Inspect test execution summaries, pass/failure metrics, confirmed bugs, and authorized evidence."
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
          description="Create a project and run approved tests to generate execution reports."
          icon={<BarChart3 className="h-5 w-5" />}
        />
      ) : (
        <div className="space-y-6">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-4">
            <StatCard label="Total Reports" value={filteredReports.length} />
            <StatCard
              label="Completed"
              value={filteredReports.filter((r) => r.overall_status === 'completed').length}
            />
            <StatCard
              label="With Failures"
              value={filteredReports.filter((r) => r.failed_tests > 0 || r.blocked_tests > 0).length}
            />
            <StatCard
              label="Confirmed Bugs"
              value={filteredReports.reduce((acc, r) => acc + r.confirmed_bugs_count, 0)}
            />
          </div>

          <Card>
            <CardBody className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-6 items-end">
              <div className="lg:col-span-2">
                <Input
                  label="Search"
                  placeholder="Report ID, project, or URL..."
                  value={search}
                  onChange={(e) => {
                    setSearch(e.target.value);
                    setPage(1);
                  }}
                />
              </div>

              <Select
                label="Project"
                value={selectedProjectFilter}
                onChange={(e) => {
                  setSelectedProjectFilter(e.target.value);
                  setPage(1);
                }}
                options={[
                  { value: 'all', label: 'All Projects' },
                  ...projects.map((p) => ({ value: String(p.id), label: p.name })),
                ]}
              />

              <Select
                label="Execution Type"
                value={typeFilter}
                onChange={(e) => {
                  setTypeFilter(e.target.value);
                  setPage(1);
                }}
                options={[
                  { value: '', label: 'All Types' },
                  { value: 'frontend', label: 'Frontend' },
                  { value: 'backend', label: 'Backend' },
                  { value: 'combined', label: 'Combined' },
                ]}
              />

              <Select
                label="Status"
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

              <div className="grid grid-cols-2 gap-2">
                <Input
                  label="From"
                  type="date"
                  value={dateFrom}
                  onChange={(e) => {
                    setDateFrom(e.target.value);
                    setPage(1);
                  }}
                />
                <Input
                  label="To"
                  type="date"
                  value={dateTo}
                  onChange={(e) => {
                    setDateTo(e.target.value);
                    setPage(1);
                  }}
                />
              </div>
            </CardBody>
          </Card>

          <DataTable
            columns={columns}
            data={paginatedReports}
            rowKey={(r) => r.execution_id}
            emptyTitle="No execution reports found"
            emptyDescription="Run an approved test suite or adjust your filters."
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
      )}
    </>
  );
}
