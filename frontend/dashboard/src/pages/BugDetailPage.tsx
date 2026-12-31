import { useCallback, useEffect, useState } from 'react';
import { useLocation, useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft, Download, Sparkles } from 'lucide-react';
import {
  explainReport,
  fetchAuthorizedBlob,
  getReportById,
  updateReportStatus,
  type BugReportRecord,
} from '../api/reportsApi';
import { PageHeader } from '../components/layout/PageHeader';
import { plainTitle, statusLabel } from '../components/testing/grouping';
import { SuggestedFixCard } from '../components/testing/SuggestedFixCard';
import { moduleFromPath, testingPath } from '../components/testing/testingPaths';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  CollapsibleCard,
  EmptyState,
  LoadingState,
  Select,
  useToast,
} from '../components/ui';

export function BugDetailPage() {
  const { reportId } = useParams<{ reportId: string }>();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const { showToast } = useToast();

  const [report, setReport] = useState<BugReportRecord | null>(null);
  const [screenshotUrl, setScreenshotUrl] = useState<string | null>(null);
  const [videoUrl, setVideoUrl] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [explaining, setExplaining] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadEvidence = useCallback(async (rep: BugReportRecord) => {
    const ssId = rep.details_json?.screenshot_artifact_id;
    const vidId = rep.details_json?.video_artifact_id;

    if (ssId) {
      try {
        const blob = await fetchAuthorizedBlob(`/api/v1/evidence/${ssId}`);
        setScreenshotUrl(URL.createObjectURL(blob));
      } catch {
        setScreenshotUrl(null);
      }
    }
    if (vidId) {
      try {
        const blob = await fetchAuthorizedBlob(`/api/v1/evidence/${vidId}`);
        setVideoUrl(URL.createObjectURL(blob));
      } catch {
        setVideoUrl(null);
      }
    }
  }, []);

  const loadDetail = useCallback(async () => {
    const id = Number(reportId);
    if (!id) {
      setError('Invalid bug report ID.');
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const rep = await getReportById(id);
      setReport(rep);
      await loadEvidence(rep);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load bug report.');
    } finally {
      setLoading(false);
    }
  }, [reportId, loadEvidence]);

  useEffect(() => {
    void loadDetail();
    return () => {
      if (screenshotUrl) URL.revokeObjectURL(screenshotUrl);
      if (videoUrl) URL.revokeObjectURL(videoUrl);
    };
  }, [loadDetail]);

  const handleStatusChange = async (next: 'open' | 'acknowledged' | 'resolved') => {
    if (!report) return;
    const updated = await updateReportStatus(report.id, next);
    setReport(updated);
    showToast({ title: 'Status updated', message: `Bug #${updated.id} is now ${next}.`, variant: 'success' });
  };

  const handleExplain = async () => {
    if (!report) return;
    setExplaining(true);
    try {
      const updated = await explainReport(report.id);
      setReport(updated);
      showToast({ title: 'Explanation generated', variant: 'success' });
    } catch (err) {
      showToast({
        title: 'Explanation failed',
        message: err instanceof Error ? err.message : 'Unable to explain bug.',
        variant: 'error',
      });
    } finally {
      setExplaining(false);
    }
  };

  const handleDownloadTrace = async (traceId: number) => {
    try {
      const blob = await fetchAuthorizedBlob(`/api/v1/evidence/${traceId}`);
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `bug_${report?.id}_trace.zip`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      showToast({
        title: 'Download failed',
        message: err instanceof Error ? err.message : 'Unable to download trace.',
        variant: 'error',
      });
    }
  };

  if (loading) {
    return <LoadingState title="Loading Bug Details & Evidence" />;
  }

  if (!report) {
    return (
      <>
        <PageHeader
          title="Bug Details"
          actions={
            <Button
              variant="secondary"
              size="sm"
              icon={<ArrowLeft className="h-3.5 w-3.5" />}
              onClick={() => navigate(testingPath(moduleFromPath(pathname), 'bugs'))}
            >
              Back
            </Button>
          }
        />
        <EmptyState title="Bug report not found" description={error ?? 'Unavailable.'} />
      </>
    );
  }

  const d = report.details_json || {};
  const traceId = d.trace_artifact_id;

  return (
    <>
      <PageHeader
        title={plainTitle(report.title)}
        description={report.route_or_endpoint}
        badge={
          <div className="flex items-center gap-2">
            <Badge tone={report.module_type === 'frontend' ? 'blue' : 'neutral'}>
              {statusLabel(report.module_type)}
            </Badge>
            <Badge tone={report.severity === 'critical' || report.severity === 'high' ? 'red' : 'amber'}>
              {statusLabel(report.severity)}
            </Badge>
          </div>
        }
        actions={
          <>
            <Button
              variant="secondary"
              size="sm"
              icon={<ArrowLeft className="h-3.5 w-3.5" />}
              onClick={() =>
                navigate(testingPath(report.module_type, 'bugs', { projectId: report.project_id }))
              }
            >
              Back
            </Button>
            <Button
              variant="primary"
              size="sm"
              loading={explaining}
              icon={<Sparkles className="h-3.5 w-3.5" />}
              onClick={() => void handleExplain()}
            >
              AI Explanation
            </Button>
          </>
        }
      />

      <div className="space-y-6">
        <Card>
          <CardHeader
            title="What went wrong"
            action={
              <div className="w-44">
                <Select
                  aria-label="Bug status"
                  value={report.status}
                  onChange={(e) =>
                    void handleStatusChange(
                      e.target.value as 'open' | 'acknowledged' | 'resolved',
                    )
                  }
                  options={[
                    { value: 'open', label: 'Open' },
                    { value: 'acknowledged', label: 'Confirmed' },
                    { value: 'resolved', label: 'Resolved' },
                  ]}
                />
              </div>
            }
          />
          <CardBody className="space-y-3 text-sm">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div>
                <p className="text-xs font-semibold text-slate-500">What should happen</p>
                <p className="mt-1 text-slate-800">{report.expected_result}</p>
              </div>
              <div>
                <p className="text-xs font-semibold text-slate-500">What happened</p>
                <p className="mt-1 text-red-700">{report.actual_result}</p>
              </div>
            </div>

            {d.response_time_ms !== undefined && d.response_time_ms !== null && (
              <div className="text-xs text-slate-600">
                <strong>Response Time:</strong> {d.response_time_ms} ms
                {d.actual_status_code ? ` · HTTP ${d.actual_status_code}` : ''}
              </div>
            )}

            {d.ai_assisted_explanation && (
              <div className="rounded-lg border border-blue-200 bg-blue-50 p-3 text-xs text-blue-900">
                <strong>AI explanation:</strong> {d.ai_assisted_explanation}
              </div>
            )}
          </CardBody>
        </Card>

        {d.suggested_fix && <SuggestedFixCard fix={d.suggested_fix} />}

        {report.module_type === 'frontend' && (
          <Card>
            <CardHeader
              title="Picture and video"
              action={
                traceId ? (
                  <Button
                    variant="secondary"
                    size="sm"
                    icon={<Download className="h-3.5 w-3.5" />}
                    onClick={() => void handleDownloadTrace(traceId)}
                  >
                    Download Trace (.zip)
                  </Button>
                ) : undefined
              }
            />
            <CardBody className="grid grid-cols-1 gap-6 lg:grid-cols-2">
              <div>
                <h4 className="mb-2 text-xs font-semibold text-slate-500">Picture</h4>
                {screenshotUrl ? (
                  <img
                    src={screenshotUrl}
                    alt={`Failure screenshot for bug ${report.id}`}
                    className="w-full rounded-lg border border-slate-200"
                  />
                ) : (
                  <p className="text-xs text-slate-500">No screenshot available.</p>
                )}
              </div>
              <div>
                <h4 className="mb-2 text-xs font-semibold text-slate-500">Video</h4>
                {videoUrl ? (
                  <video
                    controls
                    src={videoUrl}
                    className="w-full rounded-lg border border-slate-200 bg-black"
                  />
                ) : (
                  <p className="text-xs text-slate-500">No video recording available.</p>
                )}
              </div>
            </CardBody>
          </Card>
        )}

        <CollapsibleCard
          title="Technical details"
          summary="For developers: everything that was recorded."
          open={detailsOpen}
          onToggle={setDetailsOpen}
        >
          <pre className="max-h-96 overflow-auto rounded-lg border border-slate-200 bg-slate-50 p-4 font-mono text-xs text-slate-800">
            {JSON.stringify(d, null, 2)}
          </pre>
        </CollapsibleCard>
      </div>
    </>
  );
}
