import { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Bug,
  CheckCircle2,
  Clock,
  FolderKanban,
  Globe,
  ListChecks,
  Play,
  Plus,
  RefreshCw,
  Server,
  XCircle,
} from 'lucide-react';
import {
  fetchDashboardMetrics,
  type DashboardMetrics,
  type ProjectSummary,
  type TestRunSummary,
} from '../api/dashboard';
import { PageHeader } from '../components/layout/PageHeader';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  DataTable,
  EmptyState,
  LoadingState,
  StatCard,
  type TableColumn,
} from '../components/ui';

function DistributionBar({
  segments,
}: {
  segments: { label: string; value: number; colorClass: string }[];
}) {
  const total = segments.reduce((acc, s) => acc + s.value, 0);
  if (total === 0) {
    return (
      <p className="text-xs text-slate-500">
        No data recorded yet for this breakdown.
      </p>
    );
  }

  return (
    <div className="space-y-3">
      <div className="flex h-3 w-full overflow-hidden rounded-full bg-slate-100">
        {segments.map((seg) => {
          const pct = (seg.value / total) * 100;
          if (pct <= 0) return null;
          return (
            <div
              key={seg.label}
              style={{ width: `${pct}%` }}
              className={seg.colorClass}
              title={`${seg.label}: ${seg.value}`}
            />
          );
        })}
      </div>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {segments.map((seg) => (
          <div key={seg.label} className="flex items-center gap-2 text-xs text-slate-600">
            <span className={`h-2.5 w-2.5 rounded-full ${seg.colorClass}`} />
            <span>{seg.label}:</span>
            <strong className="font-semibold text-slate-900">{seg.value}</strong>
          </div>
        ))}
      </div>
    </div>
  );
}

export function DashboardPage({
  onHealthUpdate,
}: {
  onHealthUpdate?: (healthy: boolean | null) => void;
}) {
  const navigate = useNavigate();
  const [metrics, setMetrics] = useState<DashboardMetrics | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const loadMetrics = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await fetchDashboardMetrics();
      setMetrics(data);
      const healthy = Boolean(
        data.health?.status === 'ok' && data.health?.database === 'connected',
      );
      onHealthUpdate?.(healthy);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load dashboard metrics');
      onHealthUpdate?.(false);
    } finally {
      setLoading(false);
    }
  }, [onHealthUpdate]);

  useEffect(() => {
    void loadMetrics();
  }, [loadMetrics]);

  const executionColumns: TableColumn<TestRunSummary>[] = [
    {
      key: 'id',
      header: 'Run',
      render: (r) => <span className="font-medium text-slate-900">#{r.id}</span>,
    },
    {
      key: 'project',
      header: 'Project',
      render: (r) => r.project_name ?? `Project #${r.project_id}`,
    },
    {
      key: 'module',
      header: 'Module',
      render: (r) => <Badge tone={r.module_type === 'frontend' ? 'blue' : 'neutral'}>{r.module_type}</Badge>,
    },
    {
      key: 'status',
      header: 'Status',
      render: (r) => (
        <Badge
          tone={
            r.status === 'completed'
              ? 'green'
              : r.status === 'failed'
                ? 'red'
                : r.status === 'running'
                  ? 'blue'
                  : 'amber'
          }
        >
          {r.status}
        </Badge>
      ),
    },
    {
      key: 'results',
      header: 'Pass / Fail',
      render: (r) => (
        <span className="text-xs font-medium">
          <span className="text-emerald-700">{r.passed_tests} passed</span>
          {' / '}
          <span className="text-red-700">{r.failed_tests + r.error_tests} failed</span>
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
  ];

  const projectColumns: TableColumn<ProjectSummary>[] = [
    {
      key: 'name',
      header: 'Project',
      render: (p) => (
        <div>
          <div className="font-medium text-slate-900">{p.name}</div>
          <div className="text-xs text-slate-500">{p.base_url}</div>
        </div>
      ),
    },
    {
      key: 'environment',
      header: 'Environment',
      render: (p) => <Badge tone="neutral">{p.environment_type}</Badge>,
    },
    {
      key: 'updated_at',
      header: 'Last Activity',
      render: (p) => (
        <span className="text-xs text-slate-500">
          {new Date(p.updated_at).toLocaleString()}
        </span>
      ),
    },
  ];

  return (
    <>
      <PageHeader
        title="Dashboard"
        description="Live overview of discovered assets, test case approvals, and Playwright execution results."
        actions={
          <>
            <Button
              variant="primary"
              size="sm"
              icon={<Plus className="h-3.5 w-3.5" />}
              onClick={() => navigate('/projects')}
            >
              New Project
            </Button>
            <Button
              variant="secondary"
              size="sm"
              icon={<Globe className="h-3.5 w-3.5" />}
              onClick={() => navigate('/frontend-testing')}
            >
              Frontend Testing
            </Button>
            <Button
              variant="secondary"
              size="sm"
              icon={<Server className="h-3.5 w-3.5" />}
              onClick={() => navigate('/backend-testing')}
            >
              Backend Testing
            </Button>
            <Button
              variant="secondary"
              size="sm"
              icon={<Bug className="h-3.5 w-3.5" />}
              onClick={() => navigate('/reports')}
            >
              Bug Reports
            </Button>
            <Button
              variant="ghost"
              size="sm"
              loading={loading}
              icon={<RefreshCw className="h-3.5 w-3.5" />}
              onClick={() => void loadMetrics()}
            >
              Refresh
            </Button>
          </>
        }
      />

      {error && (
        <div
          role="alert"
          className="mb-6 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700"
        >
          <strong className="font-semibold">Error:</strong> {error}
        </div>
      )}

      {loading && !metrics ? (
        <LoadingState
          title="Loading dashboard metrics"
          description="Aggregating projects, discovered routes, endpoints, test cases, and runs..."
        />
      ) : metrics ? (
        <div className="space-y-6">
          {/* 8 Statistics Cards */}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <StatCard
              label="Total Projects"
              value={metrics.totalProjects}
              icon={<FolderKanban className="h-4 w-4" />}
            />
            <StatCard
              label="Discovered Pages"
              value={metrics.discoveredPages}
              icon={<Globe className="h-4 w-4" />}
            />
            <StatCard
              label="Discovered Endpoints"
              value={metrics.discoveredEndpoints}
              icon={<Server className="h-4 w-4" />}
            />
            <StatCard
              label="Generated Test Cases"
              value={metrics.generatedTestCases}
              icon={<ListChecks className="h-4 w-4" />}
            />
            <StatCard
              label="Pending Approvals"
              value={metrics.pendingApprovals}
              hint={metrics.invalidatedTestCases > 0 ? `${metrics.invalidatedTestCases} invalidated` : undefined}
              icon={<Clock className="h-4 w-4" />}
            />
            <StatCard
              label="Total Executions"
              value={metrics.totalExecutions}
              icon={<Play className="h-4 w-4" />}
            />
            <StatCard
              label="Passed Tests"
              value={metrics.passedTests}
              icon={<CheckCircle2 className="h-4 w-4" />}
            />
            <StatCard
              label="Failed Tests"
              value={metrics.failedTests + metrics.errorTests}
              hint={metrics.errorTests > 0 ? `${metrics.errorTests} execution errors` : undefined}
              icon={<XCircle className="h-4 w-4" />}
            />
          </div>

          {/* Charts */}
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader
                title="Test Case Approval Distribution"
                description="Breakdown of generated test cases by review status."
              />
              <CardBody>
                <DistributionBar
                  segments={[
                    { label: 'Approved', value: metrics.approvedTestCases, colorClass: 'bg-emerald-500' },
                    { label: 'Pending', value: metrics.pendingApprovals, colorClass: 'bg-amber-400' },
                    { label: 'Invalidated', value: metrics.invalidatedTestCases, colorClass: 'bg-blue-500' },
                    { label: 'Rejected', value: metrics.rejectedTestCases, colorClass: 'bg-slate-400' },
                  ]}
                />
              </CardBody>
            </Card>

            <Card>
              <CardHeader
                title="Test Execution Outcomes"
                description="Aggregated pass, fail, and error counts across all runs."
              />
              <CardBody>
                <DistributionBar
                  segments={[
                    { label: 'Passed', value: metrics.passedTests, colorClass: 'bg-emerald-500' },
                    { label: 'Failed', value: metrics.failedTests, colorClass: 'bg-red-500' },
                    { label: 'Errors', value: metrics.errorTests, colorClass: 'bg-amber-500' },
                  ]}
                />
              </CardBody>
            </Card>
          </div>

          {/* Tables */}
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
            <Card>
              <CardHeader
                title="Recent Test Executions"
                description="Latest frontend and backend Playwright runs."
                action={
                  <Button variant="ghost" size="sm" onClick={() => navigate('/executions')}>
                    View all
                  </Button>
                }
              />
              <CardBody className="p-0">
                <DataTable
                  columns={executionColumns}
                  data={metrics.recentExecutions}
                  rowKey={(r) => r.id}
                  emptyTitle="No test executions yet"
                  emptyDescription="Approve test cases and run them from Frontend or Backend Testing."
                />
              </CardBody>
            </Card>

            <Card>
              <CardHeader
                title="Recent Project Activity"
                description="Projects ordered by most recent update."
                action={
                  <Button variant="ghost" size="sm" onClick={() => navigate('/projects')}>
                    Manage
                  </Button>
                }
              />
              <CardBody className="p-0">
                <DataTable
                  columns={projectColumns}
                  data={metrics.recentProjects}
                  rowKey={(p) => p.id}
                  emptyTitle="No projects created yet"
                  emptyDescription="Create your first project to start website and API discovery."
                />
              </CardBody>
            </Card>
          </div>
        </div>
      ) : (
        <EmptyState
          title="No dashboard data"
          description="Unable to load metrics from the backend."
        />
      )}
    </>
  );
}
