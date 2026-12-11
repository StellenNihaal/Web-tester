import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft, BarChart3, Download, Eye, Film, Image as ImageIcon, RefreshCw, StopCircle } from 'lucide-react';
import { fetchAuthorizedBlob } from '../api/reportsApi';
import {
  cancelRun,
  getRunById,
  getRunResults,
  type EvidenceArtifactRecord,
  type TestResultRecord,
  type TestRunRecord,
} from '../api/executions';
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
  type BadgeTone,
  type TableColumn,
} from '../components/ui';

function resultTone(status: string): BadgeTone {
  switch (status) {
    case 'passed':
      return 'green';
    case 'failed':
      return 'red';
    case 'error':
      return 'amber';
    case 'skipped':
      return 'neutral';
    default:
      return 'neutral';
  }
}

export function ExecutionDetailPage() {
  const { runId } = useParams<{ runId: string }>();
  const navigate = useNavigate();

  const [run, setRun] = useState<TestRunRecord | null>(null);
  const [results, setResults] = useState<TestResultRecord[]>([]);
  const [selectedResultId, setSelectedResultId] = useState<number | null>(null);
  const [videoUrl, setVideoUrl] = useState<string | null>(null);
  const [screenshotUrls, setScreenshotUrls] = useState<Array<{ id: number; label: string; url: string; sizeBytes: number }>>([]);
  const [loadingEvidence, setLoadingEvidence] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const blobUrlsRef = useRef<string[]>([]);

  const revokeLoadedBlobs = useCallback(() => {
    for (const url of blobUrlsRef.current) {
      URL.revokeObjectURL(url);
    }
    blobUrlsRef.current = [];
  }, []);

  const loadRunData = useCallback(async () => {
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
      setSelectedResultId((prev) => {
        if (prev && runResults.some((r) => r.id === prev)) return prev;
        const firstWithArtifacts = runResults.find((r) => r.artifacts.length > 0);
        return firstWithArtifacts ? firstWithArtifacts.id : (runResults[0]?.id ?? null);
      });
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load execution details.');
    } finally {
      setLoading(false);
    }
  }, [runId]);

  const selectedResult = results.find((r) => r.id === selectedResultId) ?? null;

  useEffect(() => {
    let cancelled = false;
    const loadSelectedEvidence = async () => {
      revokeLoadedBlobs();
      setVideoUrl(null);
      setScreenshotUrls([]);
      if (!selectedResult || selectedResult.artifacts.length === 0) return;

      setLoadingEvidence(true);
      const createdUrls: string[] = [];
      try {
        const videoArt = selectedResult.artifacts.find((a) => a.artifact_type === 'video');
        if (videoArt) {
          try {
            const blob = await fetchAuthorizedBlob(`/api/v1/evidence/${videoArt.id}`);
            if (!cancelled) {
              const url = URL.createObjectURL(blob);
              createdUrls.push(url);
              setVideoUrl(url);
            }
          } catch {
            // Keep null if unavailable
          }
        }

        const shots = selectedResult.artifacts.filter((a) => a.artifact_type === 'screenshot');
        const loadedShots: Array<{ id: number; label: string; url: string; sizeBytes: number }> = [];
        for (const shot of shots) {
          try {
            const blob = await fetchAuthorizedBlob(`/api/v1/evidence/${shot.id}`);
            if (!cancelled) {
              const url = URL.createObjectURL(blob);
              createdUrls.push(url);
              const filename = shot.file_path.split('/').pop() ?? `screenshot_${shot.id}.png`;
              loadedShots.push({ id: shot.id, label: filename, url, sizeBytes: shot.size_bytes });
            }
          } catch {
            // Skip failed individual screenshot
          }
        }
        if (!cancelled) {
          setScreenshotUrls(loadedShots);
        }
      } finally {
        blobUrlsRef.current = createdUrls;
        if (!cancelled) setLoadingEvidence(false);
      }
    };

    void loadSelectedEvidence();
    return () => {
      cancelled = true;
    };
  }, [selectedResult, revokeLoadedBlobs]);

  useEffect(() => {
    return () => revokeLoadedBlobs();
  }, [revokeLoadedBlobs]);

  const handleDownloadArtifact = async (art: EvidenceArtifactRecord, fallbackName: string) => {
    const blob = await fetchAuthorizedBlob(`/api/v1/evidence/${art.id}`);
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = art.file_path.split('/').pop() || fallbackName;
    a.click();
    URL.revokeObjectURL(url);
  };

  useEffect(() => {
    void loadRunData();
  }, [loadRunData]);

  // Poll backend every 2.5s while run is queued or running
  useEffect(() => {
    if (!run || (run.status !== 'queued' && run.status !== 'running')) return;
    const timer = window.setInterval(() => {
      void loadRunData();
    }, 2500);
    return () => window.clearInterval(timer);
  }, [run, loadRunData]);

  const handleCancel = async () => {
    if (!run) return;
    await cancelRun(run.id);
    await loadRunData();
  };

  const columns: TableColumn<TestResultRecord>[] = [
    {
      key: 'test_case_id',
      header: 'Test Case',
      render: (r) => <span className="font-mono text-xs font-semibold">#{r.test_case_id}</span>,
    },
    {
      key: 'status',
      header: 'Status',
      render: (r) => (
        <Badge tone={resultTone(r.status)}>
          {r.status === 'error' ? 'blocked / error' : r.status}
        </Badge>
      ),
    },
    {
      key: 'actual',
      header: 'Outcome',
      render: (r) => (
        <div className="text-xs">
          <div className="text-slate-900">{r.actual_result ?? '—'}</div>
          {r.error_description && (
            <div className="mt-0.5 text-red-600">{r.error_description}</div>
          )}
        </div>
      ),
    },
    {
      key: 'timing',
      header: 'Duration / HTTP',
      render: (r) => (
        <span className="font-mono text-xs text-slate-600">
          {r.duration_ms ?? r.response_time_ms ?? 0}ms
          {r.http_status_code ? ` · HTTP ${r.http_status_code}` : ''}
        </span>
      ),
    },
    {
      key: 'artifacts',
      header: 'Evidence',
      render: (r) =>
        r.artifacts.length === 0 ? (
          <span className="text-xs text-slate-400">—</span>
        ) : (
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant={selectedResultId === r.id ? 'primary' : 'secondary'}
              size="sm"
              icon={<Eye className="h-3.5 w-3.5" />}
              onClick={() => setSelectedResultId(r.id)}
            >
              Inspect ({r.artifacts.length})
            </Button>
          </div>
        ),
    },
  ];

  if (loading) {
    return <LoadingState title="Loading Execution Progress" />;
  }

  if (!run) {
    return (
      <>
        <PageHeader
          title="Execution Details"
          actions={
            <Button
              variant="secondary"
              size="sm"
              icon={<ArrowLeft className="h-3.5 w-3.5" />}
              onClick={() => navigate('/executions')}
            >
              Back
            </Button>
          }
        />
        <EmptyState title="Execution run not found" description={error ?? 'Unavailable.'} />
      </>
    );
  }

  return (
    <>
      <PageHeader
        title={`Execution Run #${run.id}`}
        description={`Module: ${run.module_type} · Created ${new Date(run.created_at).toLocaleString()}`}
        badge={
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
            {run.status === 'queued' ? 'pending (queued)' : run.status}
          </Badge>
        }
        actions={
          <>
            <Button
              variant="secondary"
              size="sm"
              icon={<ArrowLeft className="h-3.5 w-3.5" />}
              onClick={() => navigate('/executions')}
            >
              Back
            </Button>
            <Button
              variant="secondary"
              size="sm"
              icon={<BarChart3 className="h-3.5 w-3.5" />}
              onClick={() => navigate(`/execution-reports/${run.id}`)}
            >
              View Full Report
            </Button>
            <Button
              variant="secondary"
              size="sm"
              icon={<RefreshCw className="h-3.5 w-3.5" />}
              onClick={() => void loadRunData()}
            >
              Refresh
            </Button>
            {(run.status === 'queued' || run.status === 'running') && (
              <Button
                variant="danger"
                size="sm"
                icon={<StopCircle className="h-3.5 w-3.5" />}
                onClick={() => void handleCancel()}
              >
                Cancel Run
              </Button>
            )}
          </>
        }
      />

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-4 mb-6">
        <StatCard label="Total Tests" value={run.total_tests} />
        <StatCard label="Passed" value={run.passed_tests} />
        <StatCard label="Failed" value={run.failed_tests} />
        <StatCard label="Blocked / Errors" value={run.error_tests} />
      </div>

      <Card>
        <CardHeader
          title="Test Case Results"
          description={
            run.status === 'queued' || run.status === 'running'
              ? 'Polling backend every 2.5s for live progress...'
              : 'Final execution results from Playwright.'
          }
        />
        <CardBody className="p-0">
          <DataTable
            columns={columns}
            data={results}
            rowKey={(r) => r.id}
            emptyTitle="Waiting for test results"
            emptyDescription="Results will appear here as the worker completes each test."
          />
        </CardBody>
      </Card>

      {selectedResult && selectedResult.artifacts.length > 0 && (
        <Card className="mt-6">
          <CardHeader
            title={`Recorded Evidence — Test Case #${selectedResult.test_case_id}`}
            description={`Viewport ${run.viewport_width ?? 1920}×${run.viewport_height ?? 1080} · ${selectedResult.artifacts.length} artifact(s)`}
            action={(() => {
              const traceArt = selectedResult.artifacts.find((a) => a.artifact_type === 'trace');
              return traceArt ? (
                <Button
                  variant="secondary"
                  size="sm"
                  icon={<Download className="h-3.5 w-3.5" />}
                  onClick={() =>
                    void handleDownloadArtifact(traceArt, `run_${run.id}_result_${selectedResult.id}_trace.zip`)
                  }
                >
                  Download Trace ({Math.max(1, Math.round(traceArt.size_bytes / 1024))} KB)
                </Button>
              ) : null;
            })()}
          />
          <CardBody className="space-y-6">
            {loadingEvidence ? (
              <p className="text-sm text-slate-500">Loading authorized video and screenshots...</p>
            ) : (
              <>
                {(() => {
                  const videoArt = selectedResult.artifacts.find((a) => a.artifact_type === 'video');
                  if (!videoArt) return null;
                  return (
                    <div>
                      <div className="mb-2 flex items-center justify-between text-xs font-semibold uppercase tracking-wider text-slate-600">
                        <span className="inline-flex items-center gap-1.5">
                          <Film className="h-4 w-4 text-blue-600" />
                          Execution Video Recording ({(videoArt.size_bytes / 1024).toFixed(1)} KB)
                        </span>
                        <button
                          type="button"
                          onClick={() =>
                            void handleDownloadArtifact(videoArt, `run_${run.id}_result_${selectedResult.id}.webm`)
                          }
                          className="text-blue-600 hover:underline font-medium normal-case"
                        >
                          Download .webm
                        </button>
                      </div>
                      {videoUrl ? (
                        <video
                          src={videoUrl}
                          controls
                          preload="metadata"
                          className="w-full max-h-[540px] rounded-lg border border-slate-200 bg-black"
                        />
                      ) : (
                        <p className="text-xs text-slate-400">Video playback unavailable.</p>
                      )}
                    </div>
                  );
                })()}

                {screenshotUrls.length > 0 && (
                  <div>
                    <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-slate-600">
                      <ImageIcon className="h-4 w-4 text-blue-600" />
                      Step &amp; Final Screenshots ({screenshotUrls.length})
                    </div>
                    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
                      {screenshotUrls.map((shot) => (
                        <div key={shot.id} className="rounded-lg border border-slate-200 bg-slate-50 p-2">
                          <div className="mb-1.5 flex items-center justify-between text-[11px] font-mono text-slate-600">
                            <span className="truncate">{shot.label}</span>
                            <span>{Math.max(1, Math.round(shot.sizeBytes / 1024))} KB</span>
                          </div>
                          <img
                            src={shot.url}
                            alt={shot.label}
                            className="w-full rounded border border-slate-200 object-contain max-h-56 bg-white"
                          />
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </>
            )}
          </CardBody>
        </Card>
      )}
    </>
  );
}
