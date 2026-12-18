import { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowRight, Globe, Plus, RefreshCw, Server } from 'lucide-react';
import {
  fetchDashboardMetrics,
  type DashboardMetrics,
  type TestRunSummary,
} from '../api/dashboard';
import { formatDateTime } from '../components/dateTime';
import { PageHeader } from '../components/layout/PageHeader';
import { runBatchLabel, statusLabel } from '../components/testing/grouping';
import { testingPath } from '../components/testing/testingPaths';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  DataTable,
  EmptyState,
  LoadingState,
  Notice,
  ResultBar,
  StatStrip,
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
      <div className="flex h-2.5 w-full gap-px overflow-hidden rounded-full bg-slate-100">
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
      <div className="flex flex-wrap gap-x-5 gap-y-1.5">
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
      render: (r) => (
        <div>
          <button
            type="button"
            aria-label={`Open run ${r.id}`}
            onClick={() =>
              navigate(testingPath(r.module_type, 'execution', { projectId: r.project_id, id: r.id }))
            }
            className="text-left font-medium text-slate-900 hover:text-blue-700 hover:underline"
          >
            {r.project_name ?? `Project #${r.project_id}`}
          </button>
          <div className="whitespace-nowrap text-xs text-slate-500">
            {runBatchLabel(r)} · <span>#{r.id}</span>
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
          blocked={r.error_tests}
          total={r.total_tests}
        />
      ),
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
          {r.status === 'queued' ? 'Waiting' : statusLabel(r.status)}
        </Badge>
      ),
    },
    {
      key: 'created_at',
      header: 'Started',
      render: (r) => (
        <span className="whitespace-nowrap text-xs text-slate-500">{formatDateTime(r.created_at)}</span>
      ),
    },
  ];

  const finished = metrics ? metrics.passedTests + metrics.failedTests + metrics.errorTests : 0;
  const passRate = metrics && finished > 0 ? Math.round((metrics.passedTests / finished) * 100) : null;

  return (
    <>
      <PageHeader
        title="Dashboard"
        description="How your websites are doing, and where to continue."
        actions={
          <>
            <Button
              variant="primary"
              size="sm"
              icon={<Plus className="h-3.5 w-3.5" />}
              onClick={() => navigate('/projects', { state: { create: true } })}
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
        <Notice tone="error" className="mb-5">
          {error}
        </Notice>
      )}

      {loading && !metrics ? (
        <LoadingState
          title="Loading the dashboard"
          description="Counting projects, pages, tests and results..."
        />
      ) : metrics ? (
        <div className="space-y-5">
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            <Card>
              <CardHeader
                title="Test results"
                description={`All ${finished} test results of ${metrics.totalExecutions} run(s) so far.`}
              />
              <CardBody className="flex flex-wrap items-center gap-x-8 gap-y-4">
                <div>
                  <p className="text-4xl font-semibold tabular-nums text-slate-900">
                    {passRate === null ? '—' : `${passRate}%`}
                  </p>
                  <p className="text-xs text-slate-500">passed</p>
                </div>
                <div className="min-w-60 flex-1">
                  <DistributionBar
                    segments={[
                      { label: 'Passed', value: metrics.passedTests, colorClass: 'bg-emerald-500' },
                      { label: 'Failed', value: metrics.failedTests, colorClass: 'bg-red-500' },
                      { label: 'Blocked', value: metrics.errorTests, colorClass: 'bg-amber-400' },
                    ]}
                  />
                </div>
              </CardBody>
            </Card>

            <Card>
              <CardHeader title="Test cases" description="New tests have not been executed yet." />
              <CardBody className="flex flex-wrap items-center gap-x-8 gap-y-4">
                <div>
                  <p className="text-4xl font-semibold tabular-nums text-slate-900">
                    {metrics.generatedTestCases}
                  </p>
                  <p className="text-xs text-slate-500">tests</p>
                </div>
                <div className="min-w-60 flex-1">
                  <DistributionBar
                    segments={[
                      { label: 'Ready', value: metrics.approvedTestCases, colorClass: 'bg-blue-600' },
                      { label: 'New', value: metrics.pendingApprovals, colorClass: 'bg-sky-300' },
                      { label: 'Changed', value: metrics.invalidatedTestCases, colorClass: 'bg-violet-400' },
                      { label: 'Rejected', value: metrics.rejectedTestCases, colorClass: 'bg-slate-400' },
                    ]}
                  />
                </div>
              </CardBody>
            </Card>
          </div>

          <StatStrip
            items={[
              { label: 'Projects', value: metrics.totalProjects },
              { label: 'Website pages found', value: metrics.discoveredPages },
              { label: 'API endpoints found', value: metrics.discoveredEndpoints },
              { label: 'Runs', value: metrics.totalExecutions },
            ]}
          />

          <div className="grid grid-cols-1 items-start gap-5 xl:grid-cols-5">
            <Card className="xl:col-span-3">
              <CardHeader title="Recent runs" description="Click a run to see its tests and videos." />
              <DataTable
                flush
                columns={executionColumns}
                data={metrics.recentExecutions}
                rowKey={(r) => r.id}
                emptyTitle="No tests executed yet"
                emptyDescription="Open Frontend or Backend Testing, tick tests and click Execute."
              />
            </Card>

            <Card className="xl:col-span-2">
              <CardHeader
                title="Continue testing"
                description="Projects changed most recently."
                action={
                  <Button variant="ghost" size="sm" onClick={() => navigate('/projects')}>
                    All projects
                  </Button>
                }
              />
              {metrics.recentProjects.length === 0 ? (
                <EmptyState
                  flush
                  title="No projects created yet"
                  description="Create your first project, then crawl its website."
                />
              ) : (
                <ul className="divide-y divide-slate-100">
                  {metrics.recentProjects.map((p) => (
                    <li key={p.id} className="flex items-center justify-between gap-3 px-5 py-3">
                      <div className="min-w-0">
                        <button
                          type="button"
                          onClick={() => navigate(`/projects/${p.id}`)}
                          className="block max-w-full truncate text-left text-sm font-medium text-slate-900 hover:text-blue-700 hover:underline"
                        >
                          {p.name}
                        </button>
                        <p className="truncate text-xs text-slate-500">
                          {statusLabel(p.environment_type)} · {p.base_url}
                        </p>
                      </div>
                      <Button
                        variant="secondary"
                        size="sm"
                        aria-label={`Test ${p.name}`}
                        icon={<ArrowRight className="h-3.5 w-3.5" />}
                        onClick={() => navigate(testingPath('frontend', 'test-cases', { projectId: p.id }))}
                      >
                        Test
                      </Button>
                    </li>
                  ))}
                </ul>
              )}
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
