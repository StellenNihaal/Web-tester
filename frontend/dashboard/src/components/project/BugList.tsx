import { useCallback, useEffect, useMemo, useState } from 'react';
import { Download, Eye, RefreshCw } from 'lucide-react';
import type { Project } from '../../api/projects';
import {
  fetchAuthorizedBlob,
  listProjectReports,
  updateReportStatus,
  type BugReportRecord,
} from '../../api/reportsApi';
import { formatDateTime } from '../dateTime';
import { PageHeader } from '../layout/PageHeader';
import { plainTitle, statusLabel } from '../testing/grouping';
import {
  Badge,
  Button,
  DataTable,
  LoadingState,
  Notice,
  Select,
  StatStrip,
  useToast,
  type BadgeTone,
  type TableColumn,
} from '../ui';

function severityTone(severity: string): BadgeTone {
  switch (severity) {
    case 'critical':
    case 'high':
      return 'red';
    case 'medium':
      return 'amber';
    default:
      return 'neutral';
  }
}

/** Confirmed and possible bugs of the website and the API. */
export function BugList({ project, onOpen }: { project: Project; onOpen: (bugId: number) => void }) {
  const { showToast } = useToast();

  const projectId = project.id;
  const [reports, setReports] = useState<BugReportRecord[]>([]);

  const [kind, setKind] = useState('');
  const [severityFilter, setSeverityFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');

  const [loadingInit, setLoadingInit] = useState(true);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadReports = useCallback(async () => {
    setError(null);
    try {
      setReports(await listProjectReports(projectId));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load bug reports.');
    } finally {
      setLoadingInit(false);
    }
  }, [projectId]);

  useEffect(() => {
    void loadReports();
  }, [loadReports]);

  const filteredReports = useMemo(() => {
    return reports.filter((r) => {
      if (kind && r.module_type !== kind) return false;
      if (severityFilter && r.severity !== severityFilter) return false;
      if (statusFilter && r.status !== statusFilter) return false;
      return true;
    });
  }, [reports, kind, severityFilter, statusFilter]);

  const counts = useMemo(() => {
    let open = 0;
    let resolved = 0;
    for (const r of reports) {
      if (r.status === 'open') open += 1;
      else if (r.status === 'resolved') resolved += 1;
    }
    return { open, resolved, confirmed: reports.filter((r) => r.confirmation).length };
  }, [reports]);

  const handleStatusChange = async (
    reportId: number,
    nextStatus: 'open' | 'acknowledged' | 'resolved',
  ) => {
    try {
      await updateReportStatus(reportId, nextStatus);
      showToast({
        title: 'Status updated',
        message: `Bug #${reportId} marked ${nextStatus === 'acknowledged' ? 'confirmed' : nextStatus}.`,
        variant: 'success',
      });
      await loadReports();
    } catch (err) {
      showToast({
        title: 'Update failed',
        message: err instanceof Error ? err.message : 'Failed to update status.',
        variant: 'error',
      });
    }
  };

  const handleExport = async (format: 'pdf' | 'xlsx' | 'markdown' | 'json') => {
    setExporting(true);
    try {
      const blob = await fetchAuthorizedBlob(
        `/api/v1/projects/${projectId}/reports/export?format=${format}${kind ? `&module_type=${kind}` : ''}`,
      );
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `project_${projectId}_${kind ? `${kind}_` : ''}bugs.${format === 'markdown' ? 'md' : format}`;
      a.click();
      URL.revokeObjectURL(url);
      showToast({
        title: 'Export ready',
        message: `Downloaded ${format.toUpperCase()} report.`,
        variant: 'success',
      });
    } catch (err) {
      showToast({
        title: 'Export failed',
        message: err instanceof Error ? err.message : 'Unable to export reports.',
        variant: 'error',
      });
    } finally {
      setExporting(false);
    }
  };

  const columns: TableColumn<BugReportRecord>[] = [
    {
      key: 'title',
      header: 'Bug',
      className: 'min-w-64',
      render: (r) => (
        <div>
          <button
            type="button"
            onClick={() => onOpen(r.id)}
            className="text-left font-medium text-slate-900 hover:text-blue-700 hover:underline"
          >
            {plainTitle(r.title)}
          </button>
          <div className="break-all text-xs text-slate-500">{r.route_or_endpoint}</div>
        </div>
      ),
    },
    {
      key: 'confirmation',
      header: 'Sure?',
      render: (r) =>
        r.confirmation ? (
          <div>
            <Badge tone="red">Confirmed bug</Badge>
            <div className="mt-1 max-w-56 text-xs text-slate-500">{r.confirmation}</div>
          </div>
        ) : (
          <Badge tone="amber">Possible bug</Badge>
        ),
    },
    {
      key: 'severity',
      header: 'Severity',
      render: (r) => <Badge tone={severityTone(r.severity)}>{statusLabel(r.severity)}</Badge>,
    },
    {
      key: 'status',
      header: 'Status',
      render: (r) => (
        <select
          aria-label={`Status for bug ${r.id}`}
          value={r.status}
          onChange={(e) =>
            void handleStatusChange(
              r.id,
              e.target.value as 'open' | 'acknowledged' | 'resolved',
            )
          }
          className="h-8 rounded-lg border border-slate-300 bg-white px-2 text-xs text-slate-800"
        >
          <option value="open">Open</option>
          <option value="acknowledged">Confirmed</option>
          <option value="resolved">Resolved</option>
        </select>
      ),
    },
    {
      key: 'created_at',
      header: 'Reported',
      render: (r) => (
        <span className="text-xs text-slate-500">
          {formatDateTime(r.created_at)}
        </span>
      ),
    },
    {
      key: 'actions',
      header: '',
      className: 'text-right',
      render: (r) => (
        <Button
          variant="ghost"
          size="sm"
          icon={<Eye className="h-3.5 w-3.5" />}
          onClick={() => onOpen(r.id)}
        >
          Inspect
        </Button>
      ),
    },
  ];

  if (loadingInit) {
    return <LoadingState title="Loading the bugs" />;
  }

  return (
    <>
      <PageHeader
        section
        title="Bugs"
        description="Possible bug: a check failed, but the test may be wrong. Watch the video; if it is real, set its status to confirmed."
        actions={
            <div className="flex flex-wrap items-center gap-2">
              <Button
                variant="secondary"
                size="sm"
                loading={exporting}
                icon={<Download className="h-3.5 w-3.5" />}
                onClick={() => void handleExport('pdf')}
              >
                Export PDF
              </Button>
              <Button
                variant="secondary"
                size="sm"
                loading={exporting}
                icon={<Download className="h-3.5 w-3.5" />}
                onClick={() => void handleExport('xlsx')}
              >
                Export Excel
              </Button>
              <Button
                variant="ghost"
                size="sm"
                icon={<RefreshCw className="h-3.5 w-3.5" />}
                onClick={() => void loadReports()}
              >
                Refresh
              </Button>
            </div>
        }
      />

      {error && (
        <Notice tone="error" className="mb-5">
          {error}
        </Notice>
      )}

      <div className="space-y-4">
        <div className="flex flex-wrap items-center gap-3">
          <div className="min-w-0 flex-1 basis-80">
            <StatStrip
              items={[
                { label: 'Confirmed bugs', value: counts.confirmed, tone: 'red' },
                { label: 'Possible bugs', value: reports.length - counts.confirmed, tone: 'amber' },
                { label: 'Open', value: counts.open },
                { label: 'Resolved', value: counts.resolved, tone: 'green' },
              ]}
            />
          </div>
          <div className="w-full @xl:w-40">
            <Select
              aria-label="Kind"
              value={kind}
              onChange={(e) => setKind(e.target.value)}
              options={[
                { value: '', label: 'Website and API' },
                { value: 'frontend', label: 'Website' },
                { value: 'backend', label: 'API' },
              ]}
            />
          </div>
          <div className="w-full @xl:w-40">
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
          <div className="w-full @xl:w-44">
            <Select
              aria-label="Bug Status"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              options={[
                { value: '', label: 'All Statuses' },
                { value: 'open', label: 'Open' },
                { value: 'acknowledged', label: 'Confirmed by you' },
                { value: 'resolved', label: 'Resolved' },
              ]}
            />
          </div>
        </div>

        <DataTable
          columns={columns}
          data={filteredReports}
          rowKey={(r) => r.id}
          emptyTitle="No bug reports"
          emptyDescription="When a test finds a problem, it is listed here."
        />
      </div>
    </>
  );
}
