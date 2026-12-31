import { useCallback, useEffect, useState } from 'react';
import { useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { ArrowLeft, BarChart3, Clock, Eye, Loader2, RefreshCw, StopCircle } from 'lucide-react';
import {
  cancelRun,
  getBatchResults,
  getRunById,
  getRunResults,
  type TestResultRecord,
  type TestRunRecord,
} from '../api/executions';
import { fetchTestCases, type TestCaseItem } from '../api/testCases';
import { formatDateTime } from '../components/dateTime';
import { PageHeader } from '../components/layout/PageHeader';
import { FailureText } from '../components/testing/FailureText';
import {
  latestRunFirst,
  plainTitle,
  resultLabel,
  resultTone,
  runBatchLabel,
  statusLabel,
  testBatchName,
} from '../components/testing/grouping';
import { Severity } from '../components/testing/Severity';
import { ResultWindow } from '../components/testing/ResultWindow';
import { useBackgroundJobs } from '../context/BackgroundJobsContext';
import { RunningNow, runningRuns } from '../components/testing/RunningNow';
import { moduleFromPath, testingPath } from '../components/testing/testingPaths';
import {
  Badge,
  Button,
  Card,
  CardHeader,
  DataTable,
  EmptyState,
  LoadingState,
  Select,
  StatStrip,
  type TableColumn,
} from '../components/ui';

export function ExecutionDetailPage() {
  const { runId, batchNumber } = useParams<{
    runId: string;
    batchNumber: string;
  }>();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const [searchParams] = useSearchParams();
  const pageModule = moduleFromPath(pathname);
  // A batch shows the newest result of each of its tests, which can come from several runs.
  const isBatch = batchNumber !== undefined;
  const batchProjectId = Number(searchParams.get('project')) || 0;
  const [runsById, setRunsById] = useState<Record<number, TestRunRecord>>({});
  const [activeRunIds, setActiveRunIds] = useState<number[]>([]);
  const [batchSize, setBatchSize] = useState(0);

  const [run, setRun] = useState<TestRunRecord | null>(null);
  const [results, setResults] = useState<TestResultRecord[]>([]);
  const [testCases, setTestCases] = useState<Record<number, TestCaseItem>>({});
  const [severityFilter, setSeverityFilter] = useState('');
  const [inspectedId, setInspectedId] = useState<number | null>(null);
  /** A test was started again from its result window; the page keeps looking until it is done. */
  const [rerunJobId, setRerunJobId] = useState<number | null>(null);
  const { activeJobs, lastFinishedJob } = useBackgroundJobs();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const loadRunData = useCallback(async () => {
    if (isBatch) {
      try {
        const batch = await getBatchResults(batchProjectId, pageModule, Number(batchNumber));
        setRunsById(Object.fromEntries(batch.runs.map((r) => [r.id, r])));
        setActiveRunIds(batch.active_run_ids);
        setBatchSize(batch.test_case_count);
        setResults(batch.results);
        setRun(batch.runs[0] ?? null);
        setError(null);
      } catch (err) {
        setRun(null);
        setError(err instanceof Error ? err.message : 'Failed to load the test batch.');
      } finally {
        setLoading(false);
      }
      return;
    }
    const id = Number(runId);
    if (!id) {
      setError('Invalid run ID.');
      setLoading(false);
      return;
    }
    try {
      const [runInfo, runResults] = await Promise.all([getRunById(id), getRunResults(id)]);
      setRun(runInfo);
      setResults(runResults);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load execution details.');
    } finally {
      setLoading(false);
    }
  }, [runId, isBatch, batchProjectId, pageModule, batchNumber]);

  const inspected = results.find((r) => r.id === inspectedId) ?? null;

  useEffect(() => {
    void loadRunData();
  }, [loadRunData]);

  // The results do not carry priority and severity; they belong to the test cases.
  const projectId = run?.project_id;
  const moduleType = run?.module_type;
  useEffect(() => {
    if (!projectId || !moduleType) return;
    let active = true;
    const modules = moduleType === 'combined' ? (['frontend', 'backend'] as const) : [moduleType];
    Promise.all(modules.map((m) => fetchTestCases(projectId, m)))
      .then((lists) => {
        if (active) setTestCases(Object.fromEntries(lists.flat().map((tc) => [tc.id, tc])));
      })
      .catch(() => {
        // The results stay readable without them: the columns then show a dash.
      });
    return () => {
      active = false;
    };
  }, [projectId, moduleType]);

  // In a test batch the test that ran last comes first, so a new result is easy to find.
  const newestFirst = isBatch ? latestRunFirst(results) : results;
  const latestId = isBatch && newestFirst.length > 1 ? newestFirst[0].id : null;
  const shownResults = severityFilter
    ? newestFirst.filter((r) => testCases[r.test_case_id]?.severity === severityFilter)
    : newestFirst;

  // The tests of this page's runs that are still going, and how far each run is.
  const goingOn = runningRuns(activeJobs, isBatch ? activeRunIds : run ? [run.id] : [], results);

  // Each test of this page that is running or waiting for its turn, by its test case.
  const testState: Record<number, 'running' | 'waiting'> = {};
  goingOn.forEach((r) =>
    r.tests.forEach((t) => {
      if (t.state !== 'done' && testState[t.testCaseId] !== 'running') testState[t.testCaseId] = t.state;
    }),
  );
  const titleOf = (id: number) => {
    const title = testCases[id]?.title ?? results.find((r) => r.test_case_id === id)?.test_title;
    return title ? plainTitle(title) : `Test #${id}`;
  };
  const runningNames = Object.entries(testState)
    .filter(([, state]) => state === 'running')
    .map(([id]) => titleOf(Number(id)));

  const running =
    rerunJobId !== null || (isBatch ? activeRunIds.length > 0 : run?.status === 'queued' || run?.status === 'running');

  // The new result replaces the old one in the batch list as soon as its job is done.
  useEffect(() => {
    if (rerunJobId === null || lastFinishedJob?.id !== rerunJobId) return;
    setRerunJobId(null);
    void loadRunData();
  }, [lastFinishedJob, rerunJobId, loadRunData]);

  // Poll backend every 2.5s while run is queued or running
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => {
      void loadRunData();
    }, 2500);
    return () => window.clearInterval(timer);
  }, [running, loadRunData]);

  const handleCancel = async () => {
    if (!run) return;
    await Promise.all((isBatch ? activeRunIds : [run.id]).map((id) => cancelRun(id)));
    await loadRunData();
  };

  const columns: TableColumn<TestResultRecord>[] = [
    {
      key: 'test_case_id',
      header: 'Test',
      sticky: true,
      render: (r) => (
        <div className="min-w-40 max-w-xs font-medium text-slate-900">
          {r.test_title ? plainTitle(r.test_title) : `Test #${r.test_case_id}`}
        </div>
      ),
    },
    {
      key: 'priority',
      header: 'Priority',
      render: (r) => (
        <span className="text-xs font-medium text-slate-600">
          {String(testCases[r.test_case_id]?.structured_definition?.priority ?? '—')}
        </span>
      ),
    },
    {
      key: 'severity',
      header: 'Severity',
      render: (r) => <Severity level={testCases[r.test_case_id]?.severity} />,
    },
    {
      key: 'status',
      header: 'Status',
      render: (r) =>
        testState[r.test_case_id] ? (
          <div className="flex flex-col items-start gap-1">
            {testState[r.test_case_id] === 'running' ? (
              <Badge tone="blue">
                <Loader2 className="mr-1 h-3 w-3 animate-spin" aria-hidden />
                Running now
              </Badge>
            ) : (
              <Badge tone="neutral">
                <Clock className="mr-1 h-3 w-3" aria-hidden />
                Waiting
              </Badge>
            )}
            <span className="whitespace-nowrap text-xs text-slate-500">
              Last time: {resultLabel(r.status, r.with_warnings)}
            </span>
          </div>
        ) : (
          <Badge tone={resultTone(r.status, r.with_warnings)}>{resultLabel(r.status, r.with_warnings)}</Badge>
        ),
    },
    {
      key: 'actual',
      header: 'What happened',
      render: (r) => (
        <div className="min-w-64 max-w-xl text-sm">
          {r.explanation || r.error_description ? (
            <FailureText explanation={r.explanation} details={r.error_description} />
          ) : (
            <span className="text-slate-900">
              {r.actual_result?.replace('All assertions passed', 'All checks passed') ?? '—'}
            </span>
          )}
        </div>
      ),
    },
    ...(isBatch
      ? [
          {
            key: 'executed_at',
            header: 'Ran',
            render: (r: TestResultRecord) => (
              <div className="flex flex-col items-start gap-1">
                <span className="whitespace-nowrap text-xs text-slate-500">{formatDateTime(r.executed_at)}</span>
                {r.id === latestId && <Badge tone="blue">Latest run</Badge>}
              </div>
            ),
          },
        ]
      : []),
    {
      key: 'timing',
      header: 'Time',
      render: (r) => (
        <span className="whitespace-nowrap text-xs tabular-nums text-slate-600">
          {((r.duration_ms ?? r.response_time_ms ?? 0) / 1000).toFixed(1)} s
          {r.http_status_code ? ` · HTTP ${r.http_status_code}` : ''}
        </span>
      ),
    },
    {
      key: 'artifacts',
      header: '',
      render: (r) => (
        <Button
          variant="secondary"
          size="sm"
          icon={<Eye className="h-3.5 w-3.5" />}
          onClick={() => setInspectedId(r.id)}
        >
          Inspect
        </Button>
      ),
    },
  ];

  if (loading) {
    return <LoadingState title="Loading Execution Progress" />;
  }

  const counts = {
    passed: results.filter((r) => r.status === 'passed').length,
    failed: results.filter((r) => r.status === 'failed').length,
    blocked: results.filter((r) => r.status !== 'passed' && r.status !== 'failed').length,
  };

  if (!run) {
    return (
      <>
        <PageHeader
          title={isBatch ? testBatchName(Number(batchNumber)) : 'Execution Details'}
          actions={
            <Button
              variant="secondary"
              size="sm"
              icon={<ArrowLeft className="h-3.5 w-3.5" />}
              onClick={() =>
                navigate(
                  testingPath(pageModule, 'execution', {
                    projectId: isBatch ? batchProjectId : null,
                  }),
                )
              }
            >
              Back
            </Button>
          }
        />
        <EmptyState
          title={isBatch ? 'No results for this test batch yet' : 'Execution run not found'}
          description={error ?? (isBatch ? 'Tick its tests in step 2 and click Execute.' : 'Unavailable.')}
        />
      </>
    );
  }

  return (
    <>
      <PageHeader
        title={isBatch ? testBatchName(Number(batchNumber)) : runBatchLabel(run)}
        description={
          isBatch
            ? `${results.length} of ${batchSize} test(s) run · the newest result of each test, latest run first`
            : `Run #${run.id} · started ${formatDateTime(run.created_at)}`
        }
        badge={
          isBatch ? (
            running ? (
              <Badge tone="blue">Running</Badge>
            ) : undefined
          ) : (
            <Badge
              tone={
                run.status === 'completed'
                  ? 'green'
                  : run.status === 'running'
                    ? 'blue'
                    : run.status === 'queued'
                      ? 'amber'
                      : 'red'
              }
            >
              {run.status === 'queued' ? 'Waiting' : statusLabel(run.status)}
            </Badge>
          )
        }
        actions={
          <>
            <Button
              variant="secondary"
              size="sm"
              icon={<ArrowLeft className="h-3.5 w-3.5" />}
              onClick={() =>
                navigate(
                  testingPath(run.module_type, 'execution', {
                    projectId: run.project_id,
                  }),
                )
              }
            >
              Back
            </Button>
            {!isBatch && (
              <Button
                variant="secondary"
                size="sm"
                icon={<BarChart3 className="h-3.5 w-3.5" />}
                onClick={() =>
                  navigate(
                    testingPath(run.module_type, 'reports', {
                      projectId: run.project_id,
                      id: run.id,
                    }),
                  )
                }
              >
                View Full Report
              </Button>
            )}
            <Button
              variant="secondary"
              size="sm"
              icon={<RefreshCw className="h-3.5 w-3.5" />}
              onClick={() => void loadRunData()}
            >
              Refresh
            </Button>
            {running && (
              <Button
                variant="danger"
                size="sm"
                icon={<StopCircle className="h-3.5 w-3.5" />}
                onClick={() => void handleCancel()}
              >
                {isBatch ? 'Cancel' : 'Cancel Run'}
              </Button>
            )}
          </>
        }
      />

      <RunningNow
        runs={goingOn}
        titles={Object.fromEntries(goingOn.flatMap((r) => r.tests).map((t) => [t.testCaseId, titleOf(t.testCaseId)]))}
      />

      <div className="mb-5">
        <StatStrip
          items={[
            {
              label: 'Tests',
              value: isBatch ? results.length : run.total_tests,
            },
            {
              label: 'Passed',
              value: isBatch ? counts.passed : run.passed_tests,
              tone: 'green',
            },
            ...[
              {
                label: 'Failed',
                value: isBatch ? counts.failed : run.failed_tests,
                tone: 'red' as const,
              },
              {
                label: 'Blocked',
                value: isBatch ? counts.blocked : run.error_tests,
                tone: 'amber' as const,
              },
            ].map((item) => ({
              ...item,
              tone: item.value > 0 ? item.tone : ('neutral' as const),
            })),
          ]}
        />
      </div>

      <Card>
        <CardHeader
          title="Test Case Results"
          description={
            runningNames.length > 0 ? (
              <span className="inline-flex items-center gap-1.5 font-medium text-blue-700">
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />
                Running now: {runningNames.join(', ')}
              </span>
            ) : running ? (
              'New results appear here by themselves.'
            ) : (
              'Click Inspect to see the video, the steps and the pictures of a test.'
            )
          }
          action={
            <div className="w-40">
              <Select
                aria-label="Severity"
                value={severityFilter}
                onChange={(e) => setSeverityFilter(e.target.value)}
                options={[
                  { value: '', label: 'All Severities' },
                  { value: 'critical', label: 'Critical' },
                  { value: 'high', label: 'High' },
                  { value: 'medium', label: 'Medium' },
                  { value: 'low', label: 'Low' },
                ]}
              />
            </div>
          }
        />
        <DataTable
          flush
          columns={columns}
          data={shownResults}
          rowKey={(r) => r.id}
          maxHeight="calc(100vh - 9rem)"
          rowClassName={(r) => (testState[r.test_case_id] === 'running' ? 'wt-running' : '')}
          emptyTitle={results.length > 0 ? 'No tests with this severity' : 'Waiting for test results'}
          emptyDescription={
            results.length > 0
              ? 'Choose All Severities to see every test.'
              : 'Results will appear here as each test finishes.'
          }
        />
      </Card>

      {inspected && (
        <ResultWindow
          key={inspected.id}
          run={runsById[inspected.test_run_id] ?? run}
          result={inspected}
          onClose={() => setInspectedId(null)}
          onRunAgain={setRerunJobId}
        />
      )}
    </>
  );
}
