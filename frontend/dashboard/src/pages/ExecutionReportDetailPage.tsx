import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate, useParams } from 'react-router-dom';
import {
  Activity,
  AlertTriangle,
  ArrowLeft,
  Bug,
  ChevronDown,
  ChevronRight,
  Download,
  ExternalLink,
  Eye,
  FileSpreadsheet,
  FileText,
  Film,
  Image as ImageIcon,
  RefreshCw,
  ServerCrash,
  ShieldAlert,
  Terminal,
  Timer,
} from 'lucide-react';
import {
  fetchAuthorizedBlob,
  generateExecutionReport,
  getExecutionReport,
  type ExecutionReportResponse,
  type ExecutionTestCaseResult,
  type RedactedEvidenceItem,
} from '../api/reportsApi';
import { getRunById, type TestRunRecord } from '../api/executions';
import { formatDateTime } from '../components/dateTime';
import { PageHeader } from '../components/layout/PageHeader';
import { describeStep } from '../components/testing/describeTest';
import { FailureText } from '../components/testing/FailureText';
import { plainTitle, runBatchLabel, statusLabel } from '../components/testing/grouping';
import { moduleFromPath, testingPath } from '../components/testing/testingPaths';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  CollapsibleCard,
  EmptyState,
  Input,
  LoadingState,
  Modal,
  useToast,
  type BadgeTone,
} from '../components/ui';

type ReportTab = 'overview' | 'results' | 'failures' | 'evidence';
type StatusFilter =
  | ''
  | 'passed'
  | 'passed_with_warnings'
  | 'failed'
  | 'blocked'
  | 'skipped'
  | 'inconclusive';

function resolveExecutionState(
  tc: ExecutionTestCaseResult,
  overallStatus?: string,
): string {
  if (tc.execution_state) return tc.execution_state;
  if (tc.failure_category === 'INFRASTRUCTURE_ERROR') return 'EXECUTION_ERROR';
  if (overallStatus === 'cancelled' && tc.execution_status === 'skipped') return 'CANCELLED';
  return 'COMPLETED';
}

function resolveFunctionalOutcome(tc: ExecutionTestCaseResult): string {
  if (tc.functional_outcome) return tc.functional_outcome;
  const st = (tc.execution_status || '').toLowerCase();
  if (st === 'passed_with_warnings') return 'PASSED_WITH_WARNINGS';
  if (st === 'passed') return 'PASSED';
  if (st === 'failed') return 'FAILED';
  return 'INCONCLUSIVE';
}

function resolveBugClassification(tc: ExecutionTestCaseResult): string | null {
  if (tc.bug_classification !== undefined) return tc.bug_classification;
  if (!tc.failure_category || tc.failure_category === 'PASSED' || tc.failure_category === 'SKIPPED') {
    return null;
  }
  if (tc.failure_category === 'SUSPECTED_FAILURE') return 'POTENTIAL_BUG';
  return tc.failure_category;
}

function executionStateTone(state: string): BadgeTone {
  switch (state) {
    case 'COMPLETED':
      return 'green';
    case 'EXECUTION_ERROR':
      return 'red';
    case 'RUNNING':
      return 'blue';
    case 'CANCELLED':
    case 'QUEUED':
      return 'amber';
    default:
      return 'neutral';
  }
}

function functionalOutcomeTone(outcome: string): BadgeTone {
  switch (outcome) {
    case 'PASSED':
      return 'green';
    case 'PASSED_WITH_WARNINGS':
      return 'amber';
    case 'FAILED':
      return 'red';
    default:
      return 'blue';
  }
}

function bugClassificationTone(cls?: string | null): BadgeTone {
  switch (cls) {
    case 'CONFIRMED_BUG':
    case 'INFRASTRUCTURE_ERROR':
      return 'red';
    case 'POTENTIAL_BUG':
    case 'SUSPECTED_FAILURE':
    case 'BLOCKED':
    case 'TEST_DEFINITION_ERROR':
      return 'amber';
    case 'INCONCLUSIVE':
      return 'blue';
    default:
      return 'neutral';
  }
}

/** "POTENTIAL_BUG" -> "Possible bug" */
function bugLabel(classification: string): string {
  return classification === 'POTENTIAL_BUG' || classification === 'SUSPECTED_FAILURE'
    ? 'Possible bug'
    : statusLabel(classification);
}

function resultStatusTone(status: string): BadgeTone {
  switch (status.toLowerCase()) {
    case 'passed':
      return 'green';
    case 'passed_with_warnings':
      return 'amber';
    case 'failed':
      return 'red';
    case 'blocked':
      return 'amber';
    case 'skipped':
      return 'neutral';
    default:
      return 'blue';
  }
}

function overallStatusTone(status: string): BadgeTone {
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

function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return '—';
  if (ms < 1000) return `${ms} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(2)} s`;
  const mins = Math.floor(ms / 60_000);
  const secs = ((ms % 60_000) / 1000).toFixed(1);
  return `${mins}m ${secs}s`;
}

interface DonutSegment {
  label: string;
  value: number;
  color: string;
}

function TestDistributionDonut({
  segments,
  total,
  passPercentage,
}: {
  segments: DonutSegment[];
  total: number;
  passPercentage: number;
}) {
  const radius = 64;
  const circumference = 2 * Math.PI * radius;
  const nonZero = segments.filter((s) => s.value > 0);
  let cumulative = 0;

  return (
    <div className="flex flex-col items-center gap-x-8 gap-y-5 sm:flex-row">
      <div className="relative h-40 w-40 shrink-0">
        <svg viewBox="0 0 180 180" className="h-full w-full -rotate-90" role="img" aria-label="Test distribution donut chart">
          <circle
            cx="90"
            cy="90"
            r={radius}
            fill="none"
            stroke="#e2e8f0"
            strokeWidth="20"
          />
          {total > 0 &&
            nonZero.map((seg) => {
              const fraction = seg.value / total;
              const dash = fraction * circumference;
              const offset = -cumulative * circumference;
              cumulative += fraction;
              return (
                <circle
                  key={seg.label}
                  cx="90"
                  cy="90"
                  r={radius}
                  fill="none"
                  stroke={seg.color}
                  strokeWidth="20"
                  strokeDasharray={`${dash} ${circumference}`}
                  strokeDashoffset={offset}
                  strokeLinecap="butt"
                />
              );
            })}
        </svg>
        <div className="absolute inset-0 flex flex-col items-center justify-center text-center">
          <span className="text-2xl font-bold text-slate-900">{passPercentage}%</span>
          <span className="text-xs text-slate-500">
            passed
          </span>
        </div>
      </div>

      <ul className="w-full flex-1 divide-y divide-slate-100 text-sm">
        {segments.map((seg) => (
          <li
            key={seg.label}
            className={`flex items-center gap-2.5 py-1.5 ${seg.value > 0 ? 'text-slate-800' : 'text-slate-400'}`}
          >
            <span
              className="h-2.5 w-2.5 shrink-0 rounded-full"
              style={{ backgroundColor: seg.value > 0 ? seg.color : '#e2e8f0' }}
            />
            <span className="flex-1">{seg.label}</span>
            <span className="font-semibold tabular-nums">{seg.value}</span>
            <span className="w-14 text-right text-xs tabular-nums text-slate-500">
              {total > 0 ? ((seg.value / total) * 100).toFixed(1) : '0.0'}%
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

interface ActionTimelineItem {
  stepNumber: number;
  label: string;
  detail: string;
  status: 'passed' | 'failed' | 'blocked' | 'not run' | 'info';
  timestamp?: string | null;
  error?: string | null;
}

export function buildRecordedActionTimeline(tc: ExecutionTestCaseResult): ActionTimelineItem[] {
  const items: ActionTimelineItem[] = [];
  let idx = 1;

  if (tc.started_at) {
    items.push({
      stepNumber: idx++,
      label: tc.test_type === 'frontend' ? 'Test execution started' : 'API request execution started',
      detail: `Target: ${tc.related_target || 'N/A'}`,
      status: 'info',
      timestamp: tc.started_at,
    });
  }

  const steps = Array.isArray(tc.test_steps) ? tc.test_steps : [];
  const isBlockedOrFailed = tc.execution_status === 'failed' || tc.execution_status === 'blocked';
  const relevantLower = (tc.relevant_action ?? '').toLowerCase();
  const outcomes = tc.step_outcomes?.length === steps.length ? tc.step_outcomes : [];
  const stoppedAs = tc.execution_status === 'blocked' ? 'blocked' : 'failed';

  if (steps.length > 0) {
    const firstProblem = outcomes.findIndex((o) => o === 'failed' || o === 'error');
    steps.forEach((step, sIdx) => {
      const action = typeof step.action === 'string' ? step.action : `Step ${sIdx + 1}`;
      const target =
        typeof step.selector === 'string'
          ? step.selector
          : typeof step.url === 'string'
            ? step.url
            : typeof step.path === 'string'
              ? step.path
              : '';
      const val = typeof step.value === 'string' ? ` (${step.value})` : '';
      const matchesRelevant =
        relevantLower &&
        (relevantLower.includes(action.toLowerCase()) ||
          (action.toLowerCase() === 'navigate' && relevantLower.includes('goto')));

      let stepStatus: ActionTimelineItem['status'] = 'info';
      if (outcomes.length > 0) {
        const outcome = outcomes[sIdx];
        stepStatus = outcome === 'passed' ? 'passed' : outcome === 'not_run' ? 'not run' : outcome === 'error' ? 'blocked' : stoppedAs;
      } else if (tc.execution_status === 'passed') {
        stepStatus = 'passed';
      } else if (isBlockedOrFailed && matchesRelevant) {
        stepStatus = stoppedAs;
      }

      items.push({
        stepNumber: idx++,
        label: typeof step.action === 'string' ? describeStep(step) : action,
        // The label of a browser step says it all; its selector only means something to a developer.
        detail: target && tc.test_type !== 'frontend' ? `${target}${val}` : (tc.step_notes?.[sIdx] ?? ''),
        status: stepStatus,
        // The reason belongs to the first step that went wrong; the test may have gone on after it.
        error:
          (stepStatus === 'failed' || stepStatus === 'blocked') && (firstProblem < 0 || firstProblem === sIdx)
            ? (tc.explanation ?? tc.error_message)
            : null,
      });
    });
  } else if (tc.relevant_action) {
    items.push({
      stepNumber: idx++,
      label: tc.relevant_action,
      detail: tc.related_target || 'Recorded action',
      status: tc.execution_status === 'passed' ? 'passed' : tc.execution_status === 'blocked' ? 'blocked' : 'failed',
      error: tc.explanation ?? tc.error_message,
    });
  }

  if (
    tc.error_message &&
    !items.some((item) => item.error === (tc.explanation ?? tc.error_message))
  ) {
    items.push({
      stepNumber: idx++,
      label: outcomes.length > 0 ? 'All steps worked, but a check afterwards failed' : tc.relevant_action ? `Error during ${tc.relevant_action}` : 'Execution outcome recorded',
      detail: tc.explanation || tc.actual_result || 'Execution halted',
      status: tc.execution_status === 'blocked' ? 'blocked' : 'failed',
      timestamp: tc.ended_at,
      error: tc.explanation ?? tc.error_message,
    });
  } else if (tc.ended_at || tc.actual_result) {
    items.push({
      stepNumber: idx++,
      label: tc.execution_status === 'passed' ? 'Test finished: passed' : `Test finished: ${tc.execution_status}`,
      detail: tc.execution_status === 'passed' ? tc.actual_result || '' : '',
      status: tc.execution_status === 'passed' ? 'passed' : tc.execution_status === 'blocked' ? 'blocked' : 'failed',
      timestamp: tc.ended_at,
    });
  }

  return items;
}

export function ExecutionReportDetailPage() {
  const { runId } = useParams<{ runId: string }>();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const { showToast } = useToast();

  const [report, setReport] = useState<ExecutionReportResponse | null>(null);
  const [runMeta, setRunMeta] = useState<TestRunRecord | null>(null);
  const [activeTab, setActiveTab] = useState<ReportTab>('overview');
  const [loading, setLoading] = useState(true);
  const [exporting, setExporting] = useState<'pdf' | 'csv' | null>(null);
  const [syncing, setSyncing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [timingOpen, setTimingOpen] = useState(false);
  const [resultSearch, setResultSearch] = useState('');
  const [resultStatusFilter, setResultStatusFilter] = useState<StatusFilter>('');
  const [expandedRowId, setExpandedRowId] = useState<number | null>(null);
  const [selectedCase, setSelectedCase] = useState<ExecutionTestCaseResult | null>(null);

  const [evidenceResultId, setEvidenceResultId] = useState<number | null>(null);
  const [videoUrl, setVideoUrl] = useState<string | null>(null);
  const [screenshotPreviews, setScreenshotPreviews] = useState<
    Array<{ id: number; label: string; url: string; sizeBytes: number; createdAt: string }>
  >([]);
  const [lightboxImage, setLightboxImage] = useState<{ label: string; url: string } | null>(null);
  const [loadingEvidence, setLoadingEvidence] = useState(false);
  const blobUrlsRef = useRef<string[]>([]);

  const revokeBlobs = useCallback(() => {
    for (const u of blobUrlsRef.current) URL.revokeObjectURL(u);
    blobUrlsRef.current = [];
  }, []);

  const loadReport = useCallback(async () => {
    const id = Number(runId);
    if (!id) {
      setError('Invalid execution ID.');
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const [rep, runInfo] = await Promise.all([
        getExecutionReport(id),
        getRunById(id).catch(() => null),
      ]);
      setReport(rep);
      setRunMeta(runInfo);
      const firstWithEvidence =
        rep.test_case_results.find(
          (r) =>
            r.evidence.videos.length > 0 ||
            r.evidence.screenshots.length > 0 ||
            r.evidence.traces.length > 0 ||
            r.evidence.console_logs.length > 0 ||
            r.evidence.network_errors.length > 0 ||
            r.evidence.api_request !== null,
        ) ?? rep.test_case_results[0] ?? null;
      setEvidenceResultId(firstWithEvidence ? firstWithEvidence.test_result_id : null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load execution report.');
    } finally {
      setLoading(false);
    }
  }, [runId]);

  useEffect(() => {
    void loadReport();
  }, [loadReport]);

  const evidenceResult = useMemo(
    () =>
      report?.test_case_results.find((r) => r.test_result_id === evidenceResultId) ?? null,
    [report, evidenceResultId],
  );

  useEffect(() => {
    let cancelled = false;
    const loadAuthorizedMedia = async () => {
      revokeBlobs();
      setVideoUrl(null);
      setScreenshotPreviews([]);
      if (!evidenceResult) return;

      const { videos, screenshots } = evidenceResult.evidence;
      if (videos.length === 0 && screenshots.length === 0) return;

      setLoadingEvidence(true);
      const created: string[] = [];
      try {
        if (videos.length > 0) {
          try {
            const blob = await fetchAuthorizedBlob(videos[0].download_url);
            if (!cancelled) {
              const url = URL.createObjectURL(blob);
              created.push(url);
              setVideoUrl(url);
            }
          } catch {
            // Keep null if video fetch fails
          }
        }
        const shots: Array<{
          id: number;
          label: string;
          url: string;
          sizeBytes: number;
          createdAt: string;
        }> = [];
        for (const shot of screenshots) {
          try {
            const blob = await fetchAuthorizedBlob(shot.download_url);
            if (!cancelled) {
              const url = URL.createObjectURL(blob);
              created.push(url);
              shots.push({
                id: shot.id,
                label: shot.file_path.split('/').pop() ?? `screenshot_${shot.id}.png`,
                url,
                sizeBytes: shot.size_bytes,
                createdAt: shot.created_at,
              });
            }
          } catch {
            // Skip unreadable screenshot
          }
        }
        if (!cancelled) setScreenshotPreviews(shots);
      } finally {
        blobUrlsRef.current = created;
        if (!cancelled) setLoadingEvidence(false);
      }
    };

    void loadAuthorizedMedia();
    return () => {
      cancelled = true;
    };
  }, [evidenceResult, revokeBlobs]);

  useEffect(() => () => revokeBlobs(), [revokeBlobs]);

  const handleExport = async (format: 'pdf' | 'csv') => {
    if (!report) return;
    setExporting(format);
    try {
      const blob = await fetchAuthorizedBlob(
        `/api/v1/runs/${report.summary.execution_id}/report/export?format=${format}`,
      );
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `execution_${report.summary.execution_id}_report.${format}`;
      a.click();
      URL.revokeObjectURL(url);
      showToast({
        title: `Exported ${format.toUpperCase()}`,
        message: `Execution #${report.summary.execution_id} report downloaded.`,
        variant: 'success',
      });
    } catch (err) {
      showToast({
        title: 'Export failed',
        message: err instanceof Error ? err.message : 'Unable to export report.',
        variant: 'error',
      });
    } finally {
      setExporting(null);
    }
  };

  const handleSyncReport = async () => {
    if (!report) return;
    setSyncing(true);
    try {
      const updated = await generateExecutionReport(report.summary.execution_id);
      setReport(updated);
      showToast({ title: 'Report refreshed', variant: 'success' });
    } catch (err) {
      showToast({
        title: 'Refresh failed',
        message: err instanceof Error ? err.message : 'Unable to refresh report.',
        variant: 'error',
      });
    } finally {
      setSyncing(false);
    }
  };

  const handleDownloadArtifact = async (art: RedactedEvidenceItem) => {
    try {
      const blob = await fetchAuthorizedBlob(art.download_url);
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = art.file_path.split('/').pop() ?? `artifact_${art.id}`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      showToast({
        title: 'Download failed',
        message: err instanceof Error ? err.message : 'Unable to download artifact.',
        variant: 'error',
      });
    }
  };

  const jumpToEvidence = (testResultId: number) => {
    setEvidenceResultId(testResultId);
    setActiveTab('evidence');
  };

  const filteredResults = useMemo(() => {
    if (!report) return [];
    const q = resultSearch.trim().toLowerCase();
    return report.test_case_results.filter((tc) => {
      const outcome = resolveFunctionalOutcome(tc);
      const bugCls = resolveBugClassification(tc);
      if (resultStatusFilter) {
        if (resultStatusFilter === 'passed_with_warnings') {
          if (outcome !== 'PASSED_WITH_WARNINGS') {
            return false;
          }
        } else if (resultStatusFilter === 'passed') {
          if (outcome !== 'PASSED') {
            return false;
          }
        } else if (resultStatusFilter === 'failed') {
          if (outcome !== 'FAILED' && tc.execution_status !== 'failed') {
            return false;
          }
        } else if (resultStatusFilter === 'inconclusive') {
          if (
            bugCls !== 'INCONCLUSIVE' &&
            outcome !== 'INCONCLUSIVE' &&
            tc.failure_category !== 'INCONCLUSIVE' &&
            tc.execution_status !== 'inconclusive'
          ) {
            return false;
          }
        } else if (tc.execution_status !== resultStatusFilter) {
          return false;
        }
      }
      if (!q) return true;
      return (
        String(tc.test_case_id).includes(q) ||
        (tc.test_code ?? '').toLowerCase().includes(q) ||
        tc.test_title.toLowerCase().includes(q) ||
        tc.related_target.toLowerCase().includes(q) ||
        (bugCls ?? tc.failure_category ?? '').toLowerCase().includes(q) ||
        outcome.toLowerCase().includes(q)
      );
    });
  }, [report, resultSearch, resultStatusFilter]);

  if (loading) {
    return <LoadingState title="Loading Execution Report" />;
  }

  if (!report) {
    return (
      <>
        <PageHeader
          title="Execution Report"
          actions={
            <Button
              variant="secondary"
              size="sm"
              icon={<ArrowLeft className="h-3.5 w-3.5" />}
              onClick={() => navigate(testingPath(moduleFromPath(pathname), 'reports'))}
            >
              Back to Reports
            </Button>
          }
        />
        <EmptyState title="Report unavailable" description={error ?? 'Execution report not found.'} />
      </>
    );
  }

  const { summary, statistics, bugs_and_failures } = report;
  const timing = summary.timing;
  const passedWithWarningsCount = statistics.passed_with_warnings_tests ?? 0;
  const warningPercentage = statistics.warning_percentage ?? 0;
  const infraErrorsCount = statistics.infrastructure_errors ?? 0;
  const confirmedBugsCount = statistics.confirmed_bugs ?? bugs_and_failures.confirmed_bugs.length;
  const suspectedFailuresCount =
    statistics.suspected_failures ?? bugs_and_failures.suspected_failures.length;

  const blockedResults = report.test_case_results.filter((r) => {
    const cls = resolveBugClassification(r);
    return cls === 'BLOCKED' || (r.execution_status === 'blocked' && cls !== 'INFRASTRUCTURE_ERROR');
  });
  const infraResults = report.test_case_results.filter(
    (r) => resolveBugClassification(r) === 'INFRASTRUCTURE_ERROR',
  );
  const inconclusiveResults = report.test_case_results.filter(
    (r) => resolveBugClassification(r) === 'INCONCLUSIVE',
  );

  const totalArtifactsCount = report.test_case_results.reduce(
    (acc, r) =>
      acc + r.evidence.screenshots.length + r.evidence.videos.length + r.evidence.traces.length,
    0,
  );
  const allArtifactTimestamps = report.test_case_results
    .flatMap((r) => [...r.evidence.screenshots, ...r.evidence.videos, ...r.evidence.traces])
    .map((a) => a.created_at)
    .sort();

  const donutSegments: DonutSegment[] = [
    { label: 'Passed', value: statistics.passed_tests, color: '#10b981' },
    { label: 'Passed w/ Warnings', value: passedWithWarningsCount, color: '#eab308' },
    { label: 'Failed', value: statistics.failed_tests, color: '#ef4444' },
    { label: 'Blocked', value: statistics.blocked_tests, color: '#f59e0b' },
    { label: 'Infra Error', value: infraErrorsCount, color: '#a855f7' },
    { label: 'Skipped', value: statistics.skipped_tests, color: '#94a3b8' },
    { label: 'Inconclusive', value: statistics.inconclusive_tests, color: '#3b82f6' },
  ];

  const queueMs = timing?.queue_wait_ms ?? 0;
  const testSumMs = timing?.sum_test_durations_ms ?? 0;
  const overheadMs = Math.max(0, timing?.browser_and_overhead_ms ?? 0);
  const durationBarTotal = Math.max(1, queueMs + testSumMs + overheadMs);

  const problemCount =
    confirmedBugsCount +
    suspectedFailuresCount +
    blockedResults.length +
    infraResults.length +
    inconclusiveResults.length;

  const tabs: Array<{ id: ReportTab; label: string }> = [
    { id: 'overview', label: 'Overview' },
    { id: 'results', label: `Test Cases (${report.test_case_results.length})` },
    {
      id: 'failures',
      label: `Failure Analysis (${problemCount})`,
    },
    { id: 'evidence', label: `Evidence (${totalArtifactsCount})` },
  ];

  const filterButtons: Array<{ value: StatusFilter; label: string; count: number }> = [
    { value: '', label: 'All', count: report.test_case_results.length },
    { value: 'passed', label: 'Passed', count: statistics.passed_tests },
    { value: 'passed_with_warnings', label: 'Passed with Warnings', count: passedWithWarningsCount },
    { value: 'failed', label: 'Failed', count: statistics.failed_tests },
    { value: 'blocked', label: 'Blocked', count: statistics.blocked_tests + infraErrorsCount },
    { value: 'skipped', label: 'Skipped', count: statistics.skipped_tests },
    { value: 'inconclusive', label: 'Inconclusive', count: statistics.inconclusive_tests },
  ];

  return (
    <div className="space-y-6">
      <PageHeader
        title={`Execution Report #${summary.execution_id}`}
        description={[
          runMeta ? runBatchLabel(runMeta) : summary.project_name,
          formatDateTime(summary.start_time ?? summary.queued_at),
          `took ${formatDuration(summary.total_duration_ms)}`,
        ].join(' · ')}
        badge={
          <div className="flex items-center gap-2">
            <Badge tone={overallStatusTone(summary.overall_status)}>
              {statusLabel(summary.overall_status)}
            </Badge>
          </div>
        }
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="secondary"
              size="sm"
              icon={<ArrowLeft className="h-3.5 w-3.5" />}
              onClick={() =>
                navigate(testingPath(summary.execution_type, 'reports', { projectId: summary.project_id }))
              }
            >
              Back
            </Button>
            <Button
              variant="secondary"
              size="sm"
              icon={<ExternalLink className="h-3.5 w-3.5" />}
              onClick={() =>
                navigate(
                  testingPath(summary.execution_type, 'execution', {
                    projectId: summary.project_id,
                    id: summary.execution_id,
                  }),
                )
              }
            >
              Open Run
            </Button>
            <Button
              variant="secondary"
              size="sm"
              loading={syncing}
              icon={<RefreshCw className="h-3.5 w-3.5" />}
              onClick={() => void handleSyncReport()}
            >
              Refresh
            </Button>
            <Button
              variant="secondary"
              size="sm"
              loading={exporting === 'csv'}
              icon={<FileSpreadsheet className="h-3.5 w-3.5" />}
              onClick={() => void handleExport('csv')}
            >
              Export CSV
            </Button>
            <Button
              variant="primary"
              size="sm"
              loading={exporting === 'pdf'}
              icon={<FileText className="h-3.5 w-3.5" />}
              onClick={() => void handleExport('pdf')}
            >
              Download PDF
            </Button>
          </div>
        }
      />

      {/* Navigation Tabs */}
      <div className="border-b border-slate-200">
        <nav aria-label="Report Sections" className="flex flex-wrap gap-2">
          {tabs.map((tab) => (
            <button
              key={tab.id}
              type="button"
              onClick={() => setActiveTab(tab.id)}
              className={`border-b-2 px-4 py-2.5 text-sm font-medium transition-colors ${activeTab === tab.id
                ? 'border-blue-600 text-blue-600'
                : 'border-transparent text-slate-500 hover:text-slate-900'
                }`}
            >
              {tab.label}
            </button>
          ))}
        </nav>
      </div>

      {/* TAB 1: OVERVIEW & TIMELINE */}
      {activeTab === 'overview' && (
        <div className="space-y-6">
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            <Card>
              <CardHeader
                title={`Results of ${statistics.total_test_cases} test(s)`}
                description={`Pass Rate: ${statistics.pass_percentage}% · Warning Rate: ${warningPercentage}% · Failure Rate: ${statistics.failure_percentage}%`}
              />
              <CardBody>
                <TestDistributionDonut
                  segments={donutSegments}
                  total={statistics.total_test_cases}
                  passPercentage={statistics.pass_percentage}
                />
              </CardBody>
            </Card>

            <Card>
              <CardHeader
                title="What to look at"
                description="Open Failure Analysis for the reason of each one."
                action={
                  <Button
                    variant="secondary"
                    size="sm"
                    disabled={problemCount === 0}
                    onClick={() => setActiveTab('failures')}
                  >
                    Show reasons
                  </Button>
                }
              />
              <CardBody className="py-2">
                <ul className="divide-y divide-slate-100 text-sm">
                  {[
                    {
                      label: 'Confirmed Bugs',
                      text: 'The website itself made an error, or you confirmed it.',
                      value: confirmedBugsCount,
                      color: 'text-red-700',
                    },
                    {
                      label: 'Possible Bugs',
                      text: 'A check failed. Watch the video to see if it is real.',
                      value: suspectedFailuresCount,
                      color: 'text-amber-700',
                    },
                    {
                      label: 'Blocked or unclear',
                      text: 'The test could not be finished, so it is not counted as a bug.',
                      value: blockedResults.length + infraResults.length + inconclusiveResults.length,
                      color: 'text-slate-700',
                    },
                  ].map((row) => (
                    <li key={row.label} className="flex items-center justify-between gap-4 py-3">
                      <span>
                        <span className="block font-medium text-slate-900">{row.label}</span>
                        <span className="text-xs text-slate-500">{row.text}</span>
                      </span>
                      <span
                        className={`text-2xl font-semibold tabular-nums ${row.value > 0 ? row.color : 'text-slate-300'}`}
                      >
                        {row.value}
                      </span>
                    </li>
                  ))}
                </ul>
              </CardBody>
            </Card>
          </div>

          <CollapsibleCard
            title="How this run went"
            icon={<Timer className="h-4 w-4" />}
            summary={`${summary.website_url} · ${summary.environment} · ended ${formatDateTime(summary.end_time)}`}
            open={timingOpen}
            onToggle={setTimingOpen}
          >
            <div className="space-y-6">
              <section className="space-y-4">
                <h4 className="text-sm font-semibold text-slate-900">Where the time went</h4>
                <div
                  role="img"
                  aria-label="Execution duration visualization"
                  className="flex h-5 w-full overflow-hidden rounded-full bg-slate-100"
                >
                  {queueMs > 0 && (
                    <div
                      style={{ width: `${(queueMs / durationBarTotal) * 100}%` }}
                      className="bg-slate-400"
                      title={`Queue Wait: ${formatDuration(queueMs)}`}
                    />
                  )}
                  {testSumMs > 0 && (
                    <div
                      style={{ width: `${(testSumMs / durationBarTotal) * 100}%` }}
                      className="bg-blue-600"
                      title={`Sum of Test Durations: ${formatDuration(testSumMs)}`}
                    />
                  )}
                  {overheadMs > 0 && (
                    <div
                      style={{ width: `${(overheadMs / durationBarTotal) * 100}%` }}
                      className="bg-amber-500"
                      title={`Browser & Worker Overhead: ${formatDuration(overheadMs)}`}
                    />
                  )}
                </div>

                <div className="grid grid-cols-2 gap-3 text-xs lg:grid-cols-4">
                  <div className="rounded-lg border border-slate-200 p-3">
                    <div className="flex items-center gap-1.5 text-slate-500">
                      <span className="h-2.5 w-2.5 rounded-full bg-slate-400" />
                      Waiting in the queue
                    </div>
                    <div className="mt-1 font-mono text-sm font-bold text-slate-900">
                      {formatDuration(timing?.queue_wait_ms)}
                    </div>
                  </div>
                  <div className="rounded-lg border border-slate-200 p-3">
                    <div className="flex items-center gap-1.5 text-slate-500">
                      <span className="h-2.5 w-2.5 rounded-full bg-blue-600" />
                      Running the tests
                    </div>
                    <div className="mt-1 font-mono text-sm font-bold text-slate-900">
                      {formatDuration(timing?.sum_test_durations_ms)}
                    </div>
                  </div>
                  <div className="rounded-lg border border-slate-200 p-3">
                    <div className="flex items-center gap-1.5 text-slate-500">
                      <span className="h-2.5 w-2.5 rounded-full bg-amber-500" />
                      Opening and closing the browser
                    </div>
                    <div className="mt-1 font-mono text-sm font-bold text-slate-900">
                      {formatDuration(timing?.browser_and_overhead_ms)}
                    </div>
                  </div>
                  <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                    <div className="text-slate-600">Altogether</div>
                    <div className="mt-1 font-mono text-sm font-bold text-slate-900">
                      {formatDuration(timing?.overall_execution_duration_ms ?? summary.total_duration_ms)}
                    </div>
                  </div>
                </div>
              </section>

              <section>
                <h4 className="mb-3 text-sm font-semibold text-slate-900">Step by step</h4>
              <ol className="relative space-y-4 border-l-2 border-slate-200 pl-6">
                <li>
                  <span className="absolute -left-[9px] flex h-4 w-4 items-center justify-center rounded-full bg-slate-700 text-[9px] text-white">
                    1
                  </span>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-sm font-semibold text-slate-900">Added to the queue</span>
                    <span className="font-mono text-xs text-slate-500">
                      {formatDateTime(summary.queued_at)}
                    </span>
                  </div>
                  <p className="text-xs text-slate-600">
                    Run #{summary.execution_id} queued for {summary.execution_type} execution
                    {timing?.queue_wait_ms !== null && timing?.queue_wait_ms !== undefined
                      ? ` · Queue wait: ${formatDuration(timing.queue_wait_ms)}`
                      : ''}
                    .
                  </p>
                </li>

                <li>
                  <span className="absolute -left-[9px] flex h-4 w-4 items-center justify-center rounded-full bg-blue-600 text-[9px] text-white">
                    2
                  </span>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-sm font-semibold text-slate-900">Started</span>
                    <span className="font-mono text-xs text-slate-500">
                      {formatDateTime(summary.start_time)}
                    </span>
                  </div>
                  <p className="text-xs text-slate-600">
                    The run started with {statistics.total_test_cases} test case(s).
                  </p>
                </li>

                <li>
                  <span className="absolute -left-[9px] flex h-4 w-4 items-center justify-center rounded-full bg-amber-500 text-[9px] text-white">
                    3
                  </span>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-sm font-semibold text-slate-900">
                      {summary.execution_type === 'frontend'
                        ? 'Browser opened'
                        : 'API tests prepared'}
                    </span>
                    <span className="font-mono text-xs text-slate-500">
                      {runMeta?.browser ? `${runMeta.browser} (${runMeta.viewport_width ?? 1280}×${runMeta.viewport_height ?? 720})` : summary.execution_type}
                    </span>
                  </div>
                  <p className="text-xs text-slate-600">
                    Opening and closing it took{' '}
                    {formatDuration(timing?.browser_and_overhead_ms)}.
                  </p>
                </li>

                <li>
                  <span className="absolute -left-[9px] flex h-4 w-4 items-center justify-center rounded-full bg-indigo-600 text-[9px] text-white">
                    4
                  </span>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-sm font-semibold text-slate-900">Tests executed</span>
                    <span className="font-mono text-xs text-slate-500">
                      {statistics.executed_test_cases} / {statistics.total_test_cases} executed
                    </span>
                  </div>
                  <p className="text-xs text-slate-600">
                    The tests themselves took {formatDuration(timing?.sum_test_durations_ms)}.
                  </p>
                </li>

                <li>
                  <span className="absolute -left-[9px] flex h-4 w-4 items-center justify-center rounded-full bg-purple-600 text-[9px] text-white">
                    5
                  </span>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-sm font-semibold text-slate-900">Pictures and videos saved</span>
                    <span className="font-mono text-xs text-slate-500">
                      {allArtifactTimestamps.length > 0
                        ? formatDateTime(allArtifactTimestamps[allArtifactTimestamps.length - 1])
                        : 'None'}
                    </span>
                  </div>
                  <p className="text-xs text-slate-600">
                    {totalArtifactsCount} file(s) saved (pictures, videos, traces).
                  </p>
                </li>

                <li>
                  <span
                    className={`absolute -left-[9px] flex h-4 w-4 items-center justify-center rounded-full text-[9px] text-white ${summary.overall_status === 'failed' ? 'bg-rose-600' : 'bg-emerald-600'
                      }`}
                  >
                    6
                  </span>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-sm font-semibold text-slate-900">
                      Finished ({statusLabel(summary.overall_status).toLowerCase()})
                    </span>
                    <span className="font-mono text-xs text-slate-500">
                      {formatDateTime(summary.end_time)}
                    </span>
                  </div>
                  <p className="text-xs text-slate-600">
                    It took {formatDuration(summary.total_duration_ms)}.
                  </p>
                </li>
              </ol>
              </section>
            </div>
          </CollapsibleCard>
        </div>
      )}

      {/* TAB 2: TEST CASES TABLE & EXPANDABLE DETAILS */}
      {activeTab === 'results' && (
        <Card>
          <CardHeader
            title="Test Cases"
            description="Click a test to see its steps and, if it did not pass, the reason."
          />
          <CardBody className="space-y-4">
            <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
              <div className="flex flex-wrap gap-1.5">
                {filterButtons.map((btn) => (
                  <button
                    key={btn.label}
                    type="button"
                    onClick={() => setResultStatusFilter(btn.value)}
                    className={`rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors ${resultStatusFilter === btn.value
                      ? 'border-blue-600 bg-blue-50 text-blue-700'
                      : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-50'
                      }`}
                  >
                    {btn.label} ({btn.count})
                  </button>
                ))}
              </div>
              <div className="w-full lg:w-72">
                <Input
                  placeholder="Search test, page or result..."
                  value={resultSearch}
                  onChange={(e) => setResultSearch(e.target.value)}
                />
              </div>
            </div>

            {filteredResults.length === 0 ? (
              <EmptyState
                title="No matching test results"
                description="Try clearing the search query or selecting All."
              />
            ) : (
              <div className="overflow-x-auto rounded-lg border border-slate-200">
                <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
                  <thead className="bg-slate-50 text-xs font-semibold text-slate-500">
                    <tr>
                      <th className="px-4 py-2.5">Test</th>
                      <th className="px-4 py-2.5">Priority</th>
                      <th className="px-4 py-2.5">Result</th>
                      <th className="px-4 py-2.5">Time</th>
                      <th className="px-4 py-2.5">What it is</th>
                      <th className="px-4 py-2.5" />
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200 bg-white">
                    {filteredResults.map((tc) => {
                      const isExpanded = expandedRowId === tc.test_result_id;
                      const timeline = isExpanded ? buildRecordedActionTimeline(tc) : [];
                      return (
                        <Fragment key={tc.test_result_id}>
                          <tr
                            onClick={() =>
                              setExpandedRowId(isExpanded ? null : tc.test_result_id)
                            }
                            className="cursor-pointer transition-colors hover:bg-slate-50"
                          >
                            <td className="min-w-64 px-4 py-3">
                              <span className="flex items-start gap-2">
                                {isExpanded ? (
                                  <ChevronDown className="mt-0.5 h-4 w-4 shrink-0 text-slate-400" />
                                ) : (
                                  <ChevronRight className="mt-0.5 h-4 w-4 shrink-0 text-slate-400" />
                                )}
                                <span>
                                  <span className="block font-medium text-slate-900">
                                    {plainTitle(tc.test_title)}
                                  </span>
                                  <span className="text-xs text-slate-500">
                                    <span className="font-mono font-semibold text-slate-600">
                                      {tc.test_code ?? `#${tc.test_case_id}`}
                                    </span>{' '}
                                    {tc.related_target}
                                  </span>
                                </span>
                              </span>
                            </td>
                            <td className="whitespace-nowrap px-4 py-3 font-mono text-xs text-slate-700">
                              {tc.priority ?? '—'}
                            </td>
                            <td className="whitespace-nowrap px-4 py-3">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <Badge tone={functionalOutcomeTone(resolveFunctionalOutcome(tc))}>
                                  {statusLabel(resolveFunctionalOutcome(tc))}
                                </Badge>
                                {resolveExecutionState(tc, summary.overall_status) !== 'COMPLETED' && (
                                  <Badge tone={executionStateTone(resolveExecutionState(tc, summary.overall_status))}>
                                    {statusLabel(resolveExecutionState(tc, summary.overall_status))}
                                  </Badge>
                                )}
                              </div>
                            </td>
                            <td className="whitespace-nowrap px-4 py-3 font-mono text-xs text-slate-600">
                              {formatDuration(tc.execution_duration_ms)}
                            </td>
                            <td className="whitespace-nowrap px-4 py-3">
                              {(() => {
                                const cls = resolveBugClassification(tc);
                                return cls ? (
                                  <Badge tone={bugClassificationTone(cls)}>{bugLabel(cls)}</Badge>
                                ) : (
                                  <span className="text-xs text-slate-400">—</span>
                                );
                              })()}
                            </td>
                            <td className="whitespace-nowrap px-4 py-3 text-right">
                              <Button
                                variant="secondary"
                                size="sm"
                                icon={<Eye className="h-3.5 w-3.5" />}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  setSelectedCase(tc);
                                }}
                              >
                                Details
                              </Button>
                            </td>
                          </tr>

                          {isExpanded && (
                            <tr className="bg-slate-50/70">
                              <td colSpan={6} className="px-6 py-5">
                                <div className="space-y-4">
                                  <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
                                    <div className="rounded-lg border border-slate-200 bg-white p-3">
                                      <div className="text-[11px] font-semibold uppercase text-slate-400">
                                        Description & Preconditions
                                      </div>
                                      <p className="mt-1 text-xs text-slate-700">
                                        {tc.test_description || 'No description provided.'}
                                      </p>
                                      {tc.preconditions.length > 0 && (
                                        <ul className="mt-2 list-disc pl-4 text-xs text-slate-600">
                                          {tc.preconditions.map((p, i) => (
                                            <li key={i}>{p}</li>
                                          ))}
                                        </ul>
                                      )}
                                    </div>

                                    <div className="rounded-lg border border-slate-200 bg-white p-3">
                                      <div className="text-[11px] font-semibold uppercase text-slate-400">
                                        Expected vs Actual
                                      </div>
                                      <p className="mt-1 text-xs text-slate-800">
                                        <span className="font-semibold">Expected:</span>{' '}
                                        {tc.expected_result || '—'}
                                      </p>
                                      <p className="mt-1 text-xs text-slate-800">
                                        <span className="font-semibold">Actual:</span>{' '}
                                        {tc.explanation ? 'Not as expected, see the reason below.' : tc.actual_result || '—'}
                                      </p>
                                    </div>

                                    <div className="rounded-lg border border-slate-200 bg-white p-3 text-xs">
                                      <div className="text-[11px] font-semibold uppercase text-slate-400">
                                        Timestamps & Evidence
                                      </div>
                                      <div className="mt-1 space-y-1 text-slate-700">
                                        <div>Start: {formatDateTime(tc.started_at)}</div>
                                        <div>End: {formatDateTime(tc.ended_at)}</div>
                                        <div>Duration: {formatDuration(tc.execution_duration_ms)}</div>
                                      </div>
                                      {(tc.evidence.screenshots.length > 0 ||
                                        tc.evidence.videos.length > 0 ||
                                        tc.evidence.traces.length > 0) && (
                                          <button
                                            type="button"
                                            onClick={() => jumpToEvidence(tc.test_result_id)}
                                            className="mt-2 text-xs font-medium text-blue-600 hover:underline"
                                          >
                                            View Evidence ({tc.evidence.screenshots.length} shots,{' '}
                                            {tc.evidence.videos.length} video,{' '}
                                            {tc.evidence.traces.length} trace) →
                                          </button>
                                        )}
                                    </div>
                                  </div>

                                  {tc.error_message && (
                                    <div className="rounded-lg border border-rose-200 bg-rose-50 p-3">
                                      <div className="text-[11px] font-semibold uppercase text-rose-700">
                                        Why it did not pass
                                      </div>
                                      <FailureText explanation={tc.explanation} details={tc.error_message} />
                                    </div>
                                  )}

                                  <div className="rounded-lg border border-slate-200 bg-white p-4">
                                    <div className="mb-3 flex items-center gap-2 text-xs font-semibold uppercase text-slate-600">
                                      <Activity className="h-3.5 w-3.5 text-blue-600" />
                                      Recorded Action Timeline
                                    </div>
                                    {timeline.length === 0 ? (
                                      <p className="text-xs text-slate-500">
                                        No step-level timeline was recorded for this test.
                                      </p>
                                    ) : (
                                      <ol className="space-y-2.5 border-l-2 border-slate-200 pl-4">
                                        {timeline.map((step) => (
                                          <li key={step.stepNumber} className="relative text-xs">
                                            <div className="flex flex-wrap items-center justify-between gap-2">
                                              <span className="font-semibold text-slate-900">
                                                {step.stepNumber}. {step.label}
                                              </span>
                                              <div className="flex items-center gap-2">
                                                {step.timestamp && (
                                                  <span className="font-mono text-[11px] text-slate-400">
                                                    {formatDateTime(step.timestamp)}
                                                  </span>
                                                )}
                                                <Badge
                                                  tone={
                                                    step.status === 'passed'
                                                      ? 'green'
                                                      : step.status === 'failed'
                                                        ? 'red'
                                                        : step.status === 'blocked'
                                                          ? 'amber'
                                                          : 'neutral'
                                                  }
                                                >
                                                  {step.status}
                                                </Badge>
                                              </div>
                                            </div>
                                            <div className="font-mono text-[11px] text-slate-600">
                                              {step.detail}
                                            </div>
                                            {step.error && (
                                              <div className="mt-1 rounded bg-rose-50 px-2 py-1 font-mono text-[11px] text-rose-800">
                                                {step.error}
                                              </div>
                                            )}
                                          </li>
                                        ))}
                                      </ol>
                                    )}
                                  </div>
                                </div>
                              </td>
                            </tr>
                          )}
                        </Fragment>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </CardBody>
        </Card>
      )}

      {/* TAB 3: FAILURE ANALYSIS */}
      {activeTab === 'failures' && (
        <div className="space-y-6">
          {problemCount === 0 && (
            <EmptyState
              title="Nothing to explain"
              description="No test of this run failed, was blocked or stayed unclear."
            />
          )}

          {/* Confirmed Bugs */}
          {bugs_and_failures.confirmed_bugs.length > 0 && (
          <Card>
            <CardHeader
              title={`Confirmed Bugs (${bugs_and_failures.confirmed_bugs.length})`}
              description="Proven by an error of the website itself, or confirmed by you."
            />
            <CardBody className="space-y-3">
              {bugs_and_failures.confirmed_bugs.map((bug) => (
                  <div
                    key={bug.bug_id}
                    className="rounded-lg border border-rose-200 bg-rose-50/40 p-4"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <Bug className="h-4 w-4 text-rose-600" />
                        <span className="font-semibold text-slate-900">{plainTitle(bug.title)}</span>
                        <Badge tone="red">{bug.severity}</Badge>
                        <Badge tone="neutral">{bug.status}</Badge>
                      </div>
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => jumpToEvidence(bug.test_result_id)}
                      >
                        View Evidence
                      </Button>
                    </div>
                    <div className="mt-2 font-mono text-xs text-slate-600">
                      Test Case #{bug.test_case_id} · Target: {bug.related_target}
                    </div>
                    <div className="mt-2 grid grid-cols-1 gap-2 text-xs md:grid-cols-2">
                      <div>
                        <span className="font-semibold text-slate-700">Expected: </span>
                        {bug.expected_behavior}
                      </div>
                      <div>
                        <span className="font-semibold text-slate-700">Actual: </span>
                        {bug.explanation ? 'Not as expected, see the reason below.' : bug.actual_behavior}
                      </div>
                    </div>
                    {bug.failure_reason && (
                      <div className="mt-2 rounded bg-white p-2"><FailureText explanation={bug.explanation} details={bug.failure_reason} /></div>
                    )}
                  </div>
                ))}
            </CardBody>
          </Card>
          )}

          {/* Suspected Failures */}
          {bugs_and_failures.suspected_failures.length > 0 && (
          <Card>
            <CardHeader
              title={`Possible Bugs (${bugs_and_failures.suspected_failures.length})`}
              description="A check failed, but the test itself may be wrong. Look at the video, then confirm it in the bug list if it is real."
            />
            <CardBody className="space-y-3">
              {bugs_and_failures.suspected_failures.map((sf) => (
                  <div
                    key={sf.test_result_id}
                    className="rounded-lg border border-amber-200 bg-amber-50/40 p-4"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <AlertTriangle className="h-4 w-4 text-amber-600" />
                        <span className="font-semibold text-slate-900">{plainTitle(sf.test_title)}</span>
                        <Badge tone={resultStatusTone(sf.execution_status)}>
                          {sf.execution_status}
                        </Badge>
                      </div>
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => jumpToEvidence(sf.test_result_id)}
                      >
                        View Evidence
                      </Button>
                    </div>
                    <div className="mt-1 font-mono text-xs text-slate-600">
                      Test Case #{sf.test_case_id} · Target: {sf.related_target}
                    </div>
                    <p className="mt-1 text-xs text-amber-800">{sf.note}</p>
                    <div className="mt-2 grid grid-cols-1 gap-2 text-xs md:grid-cols-2">
                      <div>
                        <span className="font-semibold">Expected: </span>
                        {sf.expected_behavior}
                      </div>
                      <div>
                        <span className="font-semibold">Actual: </span>
                        {sf.explanation ? 'Not as expected, see the reason below.' : sf.actual_behavior ?? '—'}
                      </div>
                    </div>
                    {sf.failure_reason && (
                      <div className="mt-2 rounded bg-white p-2"><FailureText explanation={sf.explanation} details={sf.failure_reason} /></div>
                    )}
                  </div>
                ))}
            </CardBody>
          </Card>
          )}

          {/* Blocked Tests */}
          {blockedResults.length > 0 && (
          <Card>
            <CardHeader
              title={`Blocked Tests (${blockedResults.length})`}
              description="These could not be finished, for example because a page did not open or a button was not found. They are not counted as bugs."
            />
            <CardBody className="space-y-3">
              {blockedResults.map((tc) => (
                  <div
                    key={tc.test_result_id}
                    className="rounded-lg border border-amber-200 bg-white p-4"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <ShieldAlert className="h-4 w-4 text-amber-600" />
                        <span className="font-semibold text-slate-900">
                          {plainTitle(tc.test_title)}{' '}
                          <span className="font-mono text-xs text-slate-500">
                            {tc.test_code ?? `#${tc.test_case_id}`}
                          </span>
                        </span>
                        <Badge tone="amber">Blocked</Badge>
                        {tc.priority && <Badge tone="neutral">{tc.priority}</Badge>}
                      </div>
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => jumpToEvidence(tc.test_result_id)}
                      >
                        View Evidence
                      </Button>
                    </div>
                    <div className="mt-1 font-mono text-xs text-slate-600">
                      Target: {tc.related_target}
                      {tc.relevant_action ? ` · Action: ${tc.relevant_action}` : ''}
                    </div>
                    <div className="mt-2 grid grid-cols-1 gap-2 text-xs md:grid-cols-2">
                      <div>
                        <span className="font-semibold text-slate-700">Expected: </span>
                        {tc.expected_result || '—'}
                      </div>
                      <div>
                        <span className="font-semibold text-slate-700">Actual: </span>
                        {tc.explanation ? 'Not as expected, see the reason below.' : tc.actual_result || '—'}
                      </div>
                    </div>
                    {tc.error_message && (
                      <FailureText explanation={tc.explanation} details={tc.error_message} />
                    )}
                  </div>
                ))}
            </CardBody>
          </Card>
          )}

          {/* Infrastructure Errors */}
          {infraResults.length > 0 && (
          <Card>
            <CardHeader
              title={`Infrastructure Errors (${infraResults.length})`}
              description="The browser or the network stopped the test, not the website."
            />
            <CardBody className="space-y-3">
              {infraResults.map((tc) => (
                  <div
                    key={tc.test_result_id}
                    className="rounded-lg border border-purple-200 bg-purple-50/40 p-4"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <ServerCrash className="h-4 w-4 text-purple-700" />
                        <span className="font-semibold text-slate-900">
                          {plainTitle(tc.test_title)}{' '}
                          <span className="font-mono text-xs text-slate-500">
                            {tc.test_code ?? `#${tc.test_case_id}`}
                          </span>
                        </span>
                        <Badge tone="red">Infrastructure error</Badge>
                      </div>
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => jumpToEvidence(tc.test_result_id)}
                      >
                        View Evidence
                      </Button>
                    </div>
                    <div className="mt-1 font-mono text-xs text-slate-600">
                      Target: {tc.related_target}
                    </div>
                    {tc.error_message && (
                      <FailureText explanation={tc.explanation} details={tc.error_message} />
                    )}
                  </div>
                ))}
            </CardBody>
          </Card>
          )}

          {/* Inconclusive Results (Uncorroborated Warnings / Unestablished Impact) */}
          {inconclusiveResults.length > 0 && (
          <Card>
            <CardHeader
              title={`Inconclusive Results (${inconclusiveResults.length})`}
              description="The website showed a warning, but it is not clear whether anything is broken. Not counted as bugs."
            />
            <CardBody className="space-y-3">
              {inconclusiveResults.map((tc) => (
                  <div
                    key={tc.test_result_id}
                    className="rounded-lg border border-blue-200 bg-blue-50/40 p-4"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-semibold text-slate-900">
                          {plainTitle(tc.test_title)}{' '}
                          <span className="font-mono text-xs text-slate-500">
                            {tc.test_code ?? `#${tc.test_case_id}`}
                          </span>
                        </span>
                        <Badge tone={functionalOutcomeTone(resolveFunctionalOutcome(tc))}>
                          {statusLabel(resolveFunctionalOutcome(tc))}
                        </Badge>
                        <Badge tone="blue">Inconclusive</Badge>
                      </div>
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => jumpToEvidence(tc.test_result_id)}
                      >
                        View Evidence
                      </Button>
                    </div>
                    <div className="mt-1 font-mono text-xs text-slate-600">
                      Target: {tc.related_target}
                    </div>
                    {tc.classification_evidence && (
                      <p className="mt-2 text-xs text-blue-900">{tc.classification_evidence}</p>
                    )}
                  </div>
                ))}
            </CardBody>
          </Card>
          )}
        </div>
      )}

      {/* TAB 4: EVIDENCE & RECORDING VIEWER */}
      {activeTab === 'evidence' && (
        <div className="space-y-6">
          <Card>
            <CardHeader
              title="Choose a test"
              description="Its video, pictures and recorded messages are shown below."
            />
            <CardBody>
              {report.test_case_results.length === 0 ? (
                <EmptyState
                  title="No test results"
                  description="Evidence is attached once at least one test case executes."
                />
              ) : (
                <div className="flex flex-wrap gap-2">
                  {report.test_case_results.map((tc) => (
                    <button
                      key={tc.test_result_id}
                      type="button"
                      onClick={() => setEvidenceResultId(tc.test_result_id)}
                      className={`inline-flex items-center gap-2 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors ${evidenceResultId === tc.test_result_id
                        ? 'border-blue-600 bg-blue-50 text-blue-700'
                        : 'border-slate-200 bg-white text-slate-700 hover:bg-slate-50'
                        }`}
                    >
                      <span className="font-mono">{tc.test_code ?? `#${tc.test_case_id}`}</span>
                      <span className="max-w-56 truncate">{plainTitle(tc.test_title)}</span>
                      <Badge tone={resultStatusTone(tc.execution_status)}>
                        {statusLabel(tc.execution_status)}
                      </Badge>
                    </button>
                  ))}
                </div>
              )}
            </CardBody>
          </Card>

          {evidenceResult && (
            <>
              <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
                <Card>
                  <CardHeader
                    title="Video"
                    description={
                      evidenceResult.evidence.videos.length > 0
                        ? `Test ${evidenceResult.test_code ?? `#${evidenceResult.test_case_id}`} · Captured ${formatDateTime(evidenceResult.evidence.videos[0].created_at)}`
                        : 'No browser video recorded for this test case.'
                    }
                  />
                  <CardBody>
                    {loadingEvidence ? (
                      <LoadingState title="Loading authorized video" />
                    ) : videoUrl ? (
                      <video
                        controls
                        src={videoUrl}
                        className="w-full rounded-lg border border-slate-200 bg-black"
                      />
                    ) : (
                      <div className="flex items-center gap-2 rounded-lg border border-dashed border-slate-200 p-6 text-xs text-slate-500">
                        <Film className="h-4 w-4" />
                        No video artifact available for this result.
                      </div>
                    )}
                  </CardBody>
                </Card>

                <Card>
                  <CardHeader
                    title="Pictures"
                    description={
                      evidenceResult.evidence.screenshots.length > 0
                        ? `${evidenceResult.evidence.screenshots.length} screenshot(s) for ${evidenceResult.test_code ?? `#${evidenceResult.test_case_id}`} (click to preview)`
                        : 'No screenshots captured for this test case.'
                    }
                  />
                  <CardBody>
                    {loadingEvidence ? (
                      <LoadingState title="Loading screenshots" />
                    ) : screenshotPreviews.length > 0 ? (
                      <div className="grid grid-cols-2 gap-3">
                        {screenshotPreviews.map((shot) => (
                          <button
                            key={shot.id}
                            type="button"
                            onClick={() => setLightboxImage({ label: shot.label, url: shot.url })}
                            className="group overflow-hidden rounded-lg border border-slate-200 text-left transition hover:border-blue-400"
                          >
                            <img
                              src={shot.url}
                              alt={shot.label}
                              className="h-32 w-full object-cover transition group-hover:scale-105"
                            />
                            <div className="bg-slate-50 px-2 py-1 text-[11px] text-slate-600">
                              <div className="truncate font-mono">{shot.label}</div>
                              <div className="text-[10px] text-slate-400">
                                {formatDateTime(shot.createdAt)}
                              </div>
                            </div>
                          </button>
                        ))}
                      </div>
                    ) : (
                      <div className="flex items-center gap-2 rounded-lg border border-dashed border-slate-200 p-6 text-xs text-slate-500">
                        <ImageIcon className="h-4 w-4" />
                        No screenshot artifacts available for this result.
                      </div>
                    )}
                  </CardBody>
                </Card>
              </div>

              <Card>
                <CardHeader title="Trace files (for developers)" />
                <CardBody>
                  {evidenceResult.evidence.traces.length === 0 ? (
                    <p className="text-xs text-slate-500">No trace file recorded.</p>
                  ) : (
                    <div className="flex flex-wrap gap-2">
                      {evidenceResult.evidence.traces.map((tr) => (
                        <Button
                          key={tr.id}
                          variant="secondary"
                          size="sm"
                          icon={<Download className="h-3.5 w-3.5" />}
                          onClick={() => void handleDownloadArtifact(tr)}
                        >
                          Download Trace ({Math.round(tr.size_bytes / 1024)} KB ·{' '}
                          {formatDateTime(tr.created_at)})
                        </Button>
                      ))}
                    </div>
                  )}
                </CardBody>
              </Card>

              <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
                <Card>
                  <CardHeader
                    title={`Console Logs (${evidenceResult.evidence.console_logs.length})`}
                    description={`Test Case ${evidenceResult.test_code ?? `#${evidenceResult.test_case_id}`} (sensitive fields redacted)`}
                  />
                  <CardBody>
                    {evidenceResult.evidence.console_logs.length === 0 ? (
                      <p className="text-xs text-slate-500">No console logs recorded.</p>
                    ) : (
                      <div className="max-h-72 space-y-2.5 overflow-auto">
                        {evidenceResult.evidence.console_logs.map((rawEntry, idx) => {
                          if (typeof rawEntry !== 'object' || rawEntry === null) {
                            return (
                              <pre
                                key={idx}
                                className="rounded-lg bg-slate-900 p-2.5 font-mono text-xs text-slate-100"
                              >
                                {String(rawEntry)}
                              </pre>
                            );
                          }
                          const entry = rawEntry as Record<string, unknown>;
                          const sourceFile = String(entry.source_file ?? entry.location_url ?? '');
                          const lineNum = entry.line_number as number | null | undefined;
                          const colNum = entry.column_number as number | null | undefined;
                          const stack = entry.stack ? String(entry.stack) : '';
                          const correlated = Array.isArray(entry.correlated_api_requests)
                            ? (entry.correlated_api_requests as Array<Record<string, unknown>>)
                            : [];
                          return (
                            <div
                              key={idx}
                              className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs"
                            >
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <div className="flex flex-wrap items-center gap-1.5">
                                  <Badge tone={entry.source === 'first_party' ? 'red' : 'neutral'}>
                                    {String(entry.source ?? 'unknown')}
                                  </Badge>
                                  <Badge tone={entry.relevance === 'blocking_app_error' ? 'amber' : 'neutral'}>
                                    {String(entry.relevance ?? 'log')}
                                  </Badge>
                                  {Boolean(entry.occurrences) && (
                                    <Badge tone="blue">
                                      Occurrences: {String(entry.occurrences)}
                                    </Badge>
                                  )}
                                </div>
                                {Boolean(entry.timestamp) && (
                                  <span className="font-mono text-[11px] text-slate-500">
                                    {formatDateTime(String(entry.timestamp))}
                                  </span>
                                )}
                              </div>
                              <div className="mt-1.5 font-mono font-semibold text-rose-800 break-words">
                                {String(entry.message ?? '')}
                              </div>
                              {(sourceFile || lineNum !== undefined && lineNum !== null) && (
                                <div className="mt-1 font-mono text-[11px] text-slate-600 break-all">
                                  Source: {sourceFile || 'unknown'}
                                  {lineNum !== undefined && lineNum !== null ? `:${lineNum}` : ''}
                                  {colNum !== undefined && colNum !== null ? `:${colNum}` : ''}
                                </div>
                              )}
                              {stack && (
                                <pre className="mt-2 max-h-32 overflow-auto rounded bg-slate-900 p-2 font-mono text-[11px] text-slate-100">
                                  {stack}
                                </pre>
                              )}
                              {correlated.length > 0 && (
                                <div className="mt-2 rounded border border-amber-200 bg-amber-50/70 p-2">
                                  <div className="text-[11px] font-semibold text-amber-900">
                                    Correlated API Requests ({correlated.length})
                                  </div>
                                  <ul className="mt-1 space-y-1 font-mono text-[11px] text-slate-700">
                                    {correlated.map((api, aIdx) => (
                                      <li key={aIdx} className="break-all">
                                        {String(api.method ?? 'REQ')} {String(api.url ?? '')}
                                        {api.status !== undefined && api.status !== null
                                          ? ` -> HTTP ${String(api.status)}`
                                          : ''}
                                        {api.failure ? ` (${String(api.failure)})` : ''}
                                      </li>
                                    ))}
                                  </ul>
                                </div>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </CardBody>
                </Card>

                <Card>
                  <CardHeader
                    title={`Network Errors (${evidenceResult.evidence.network_errors.length})`}
                    description={`Test Case ${evidenceResult.test_code ?? `#${evidenceResult.test_case_id}`} (sensitive fields redacted)`}
                  />
                  <CardBody>
                    {evidenceResult.evidence.network_errors.length === 0 ? (
                      <p className="text-xs text-slate-500">No network errors recorded.</p>
                    ) : (
                      <pre className="max-h-64 overflow-auto rounded-lg bg-slate-900 p-3 font-mono text-xs text-rose-200">
                        {JSON.stringify(evidenceResult.evidence.network_errors, null, 2)}
                      </pre>
                    )}
                  </CardBody>
                </Card>
              </div>

              {(evidenceResult.evidence.api_request || evidenceResult.evidence.api_response) && (
                <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
                  <Card>
                    <CardHeader
                      title={
                        summary.execution_type === 'frontend'
                          ? 'Captured Requests (Redacted)'
                          : 'API Request (Redacted)'
                      }
                    />
                    <CardBody>
                      {evidenceResult.evidence.api_request ? (
                        <pre className="max-h-64 overflow-auto rounded-lg bg-slate-900 p-3 font-mono text-xs text-slate-100">
                          {JSON.stringify(evidenceResult.evidence.api_request, null, 2)}
                        </pre>
                      ) : (
                        <p className="text-xs text-slate-500">
                          No request payload was captured for this test result.
                        </p>
                      )}
                    </CardBody>
                  </Card>
                  <Card>
                    <CardHeader
                      title={
                        summary.execution_type === 'frontend'
                          ? 'Execution Snapshot & Responses (Redacted)'
                          : 'API Response (Redacted)'
                      }
                    />
                    <CardBody>
                      {evidenceResult.evidence.api_response ? (
                        <pre className="max-h-64 overflow-auto rounded-lg bg-slate-900 p-3 font-mono text-xs text-slate-100">
                          {JSON.stringify(evidenceResult.evidence.api_response, null, 2)}
                        </pre>
                      ) : (
                        <p className="text-xs text-slate-500">
                          No response snapshot was captured for this test result.
                        </p>
                      )}
                    </CardBody>
                  </Card>
                </div>
              )}
            </>
          )}
        </div>
      )}

      {/* Modal for Full Test Case Details */}
      <Modal
        open={Boolean(selectedCase)}
        onClose={() => setSelectedCase(null)}
        maxWidthClass="max-w-2xl"
        title={
          selectedCase
            ? `${selectedCase.test_code ?? `#${selectedCase.test_case_id}`} — ${selectedCase.test_title}`
            : ''
        }
      >
        {selectedCase && (
          <div className="space-y-4 text-sm">
            <div className="grid grid-cols-1 gap-2 rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs sm:grid-cols-3">
              <div>
                <div className="text-[11px] font-semibold uppercase text-slate-500">
                  Execution State
                </div>
                <div className="mt-1">
                  <Badge tone={executionStateTone(resolveExecutionState(selectedCase, summary.overall_status))}>
                    {resolveExecutionState(selectedCase, summary.overall_status)}
                  </Badge>
                </div>
              </div>
              <div>
                <div className="text-[11px] font-semibold uppercase text-slate-500">
                  Functional Outcome
                </div>
                <div className="mt-1">
                  <Badge tone={functionalOutcomeTone(resolveFunctionalOutcome(selectedCase))}>
                    {resolveFunctionalOutcome(selectedCase)}
                  </Badge>
                </div>
              </div>
              <div>
                <div className="text-[11px] font-semibold uppercase text-slate-500">
                  Bug Classification
                </div>
                <div className="mt-1">
                  <Badge tone={bugClassificationTone(resolveBugClassification(selectedCase))}>
                    {resolveBugClassification(selectedCase) ?? 'NONE'}
                  </Badge>
                </div>
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {selectedCase.priority && <Badge tone="neutral">{selectedCase.priority}</Badge>}
              {selectedCase.confidence && (
                <Badge tone={selectedCase.confidence === 'high' ? 'red' : selectedCase.confidence === 'medium' ? 'amber' : 'blue'}>
                  Confidence: {selectedCase.confidence}
                </Badge>
              )}
              {typeof selectedCase.reproduction_count === 'number' && selectedCase.reproduction_count > 0 && (
                <Badge tone="neutral">Occurrences: {selectedCase.reproduction_count}</Badge>
              )}
              <span className="font-mono text-xs text-slate-500">
                Duration: {formatDuration(selectedCase.execution_duration_ms)}
              </span>
              <span className="font-mono text-xs text-slate-500">
                Target: {selectedCase.related_target || '—'}
              </span>
            </div>

            {selectedCase.classification_evidence && (
              <div className="rounded-lg border border-blue-200 bg-blue-50 p-2.5 text-xs text-blue-900">
                <span className="font-semibold">Classification Evidence:</span>{' '}
                {selectedCase.classification_evidence}
              </div>
            )}

            {selectedCase.test_description && (
              <div>
                <h4 className="mb-1 text-xs font-semibold uppercase text-slate-500">Description</h4>
                <p className="text-xs text-slate-700">{selectedCase.test_description}</p>
              </div>
            )}

            <div className="grid grid-cols-1 gap-2 rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs sm:grid-cols-2">
              <div>
                <span className="font-semibold text-slate-600">Started:</span>{' '}
                {formatDateTime(selectedCase.started_at)}
              </div>
              <div>
                <span className="font-semibold text-slate-600">Ended:</span>{' '}
                {formatDateTime(selectedCase.ended_at)}
              </div>
            </div>

            {selectedCase.preconditions.length > 0 && (
              <div>
                <h4 className="mb-1 text-xs font-semibold uppercase text-slate-500">
                  Preconditions
                </h4>
                <ul className="list-disc space-y-1 pl-5 text-xs text-slate-700">
                  {selectedCase.preconditions.map((p, idx) => (
                    <li key={idx}>{p}</li>
                  ))}
                </ul>
              </div>
            )}

            <div>
              <h4 className="mb-1 text-xs font-semibold uppercase text-slate-500">
                Chronological Action Timeline
              </h4>
              <ol className="space-y-2 rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs">
                {buildRecordedActionTimeline(selectedCase).map((step) => (
                  <li key={step.stepNumber} className="flex flex-col gap-0.5">
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-slate-900">
                        {step.stepNumber}. {step.label}
                      </span>
                      <Badge
                        tone={
                          step.status === 'passed'
                            ? 'green'
                            : step.status === 'failed'
                              ? 'red'
                              : step.status === 'blocked'
                                ? 'amber'
                                : 'neutral'
                        }
                      >
                        {step.status}
                      </Badge>
                    </div>
                    <span className="font-mono text-[11px] text-slate-600">{step.detail}</span>
                  </li>
                ))}
              </ol>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="rounded-lg border border-slate-200 p-3">
                <div className="text-xs font-semibold uppercase text-slate-500">
                  Expected Result
                </div>
                <p className="mt-1 text-xs text-slate-800">{selectedCase.expected_result || '—'}</p>
              </div>
              <div className="rounded-lg border border-slate-200 p-3">
                <div className="text-xs font-semibold uppercase text-slate-500">Actual Result</div>
                <p className="mt-1 text-xs text-slate-800">{selectedCase.explanation ? 'Not as expected, see the reason below.' : selectedCase.actual_result || '—'}</p>
              </div>
            </div>

            {selectedCase.error_message && (
              <div className="rounded-lg border border-rose-200 bg-rose-50 p-3">
                <div className="flex items-center gap-1.5 text-xs font-semibold text-rose-700">
                  <Terminal className="h-3.5 w-3.5" />
                  Why it did not pass
                </div>
                <FailureText explanation={selectedCase.explanation} details={selectedCase.error_message} />
              </div>
            )}

            {selectedCase.evidence.console_logs.length > 0 && (
              <div>
                <h4 className="mb-1 text-xs font-semibold uppercase text-slate-500">
                  JavaScript Errors &amp; Correlated API Requests ({selectedCase.evidence.console_logs.length})
                </h4>
                <div className="space-y-2">
                  {selectedCase.evidence.console_logs.map((rawEntry, idx) => {
                    if (typeof rawEntry !== 'object' || rawEntry === null) {
                      return (
                        <div key={idx} className="rounded border border-slate-200 bg-slate-50 p-2 font-mono text-xs">
                          {String(rawEntry)}
                        </div>
                      );
                    }
                    const entry = rawEntry as Record<string, unknown>;
                    const sourceFile = String(entry.source_file ?? entry.location_url ?? '');
                    const lineNum = entry.line_number as number | null | undefined;
                    const colNum = entry.column_number as number | null | undefined;
                    const stack = entry.stack ? String(entry.stack) : '';
                    const correlated = Array.isArray(entry.correlated_api_requests)
                      ? (entry.correlated_api_requests as Array<Record<string, unknown>>)
                      : [];
                    return (
                      <div key={idx} className="rounded-lg border border-slate-200 bg-slate-50 p-2.5 text-xs">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <Badge tone={entry.source === 'first_party' ? 'red' : 'neutral'}>
                            {String(entry.source ?? 'unknown')}
                          </Badge>
                          {Boolean(entry.occurrences) && (
                            <Badge tone="blue">Count: {String(entry.occurrences)}</Badge>
                          )}
                        </div>
                        <div className="mt-1 font-mono font-semibold text-rose-800 break-words">
                          {String(entry.message ?? '')}
                        </div>
                        {(sourceFile || (lineNum !== undefined && lineNum !== null)) && (
                          <div className="mt-1 font-mono text-[11px] text-slate-600 break-all">
                            {sourceFile || 'unknown'}
                            {lineNum !== undefined && lineNum !== null ? `:${lineNum}` : ''}
                            {colNum !== undefined && colNum !== null ? `:${colNum}` : ''}
                          </div>
                        )}
                        {stack && (
                          <pre className="mt-1.5 max-h-28 overflow-auto rounded bg-slate-900 p-2 font-mono text-[11px] text-slate-100">
                            {stack}
                          </pre>
                        )}
                        {correlated.length > 0 && (
                          <ul className="mt-1.5 space-y-0.5 rounded border border-amber-200 bg-amber-50 p-2 font-mono text-[11px] text-amber-950">
                            {correlated.map((api, aIdx) => (
                              <li key={aIdx} className="break-all">
                                {String(api.method ?? 'REQ')} {String(api.url ?? '')}
                                {api.status !== undefined && api.status !== null
                                  ? ` -> HTTP ${String(api.status)}`
                                  : ''}
                              </li>
                            ))}
                          </ul>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

            {selectedCase.timing_breakdown && (
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-2.5 text-xs text-slate-700">
                <span className="font-semibold text-slate-600">Timing Breakdown:</span>{' '}
                Navigation {formatDuration(selectedCase.timing_breakdown.navigation_ms ?? null)} · Steps{' '}
                {formatDuration(selectedCase.timing_breakdown.steps_ms ?? null)}
              </div>
            )}

            {(selectedCase.evidence.screenshots.length > 0 ||
              selectedCase.evidence.videos.length > 0 ||
              selectedCase.evidence.traces.length > 0) && (
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <span className="font-semibold text-slate-600">Artifacts:</span>
                  <Badge tone="neutral">
                    {selectedCase.evidence.screenshots.length} screenshot(s)
                  </Badge>
                  {selectedCase.evidence.videos.length > 0 && (
                    <Badge tone="neutral">{selectedCase.evidence.videos.length} video</Badge>
                  )}
                  {selectedCase.evidence.traces.length > 0 && (
                    <Badge tone="neutral">{selectedCase.evidence.traces.length} trace</Badge>
                  )}
                </div>
              )}
          </div>
        )}
      </Modal>

      {/* Lightbox Modal for Screenshot Preview */}
      <Modal
        open={Boolean(lightboxImage)}
        onClose={() => setLightboxImage(null)}
        title={lightboxImage?.label ?? 'Screenshot Preview'}
      >
        {lightboxImage && (
          <img
            src={lightboxImage.url}
            alt={lightboxImage.label}
            className="max-h-[75vh] w-full rounded-lg object-contain"
          />
        )}
      </Modal>
    </div>
  );
}
