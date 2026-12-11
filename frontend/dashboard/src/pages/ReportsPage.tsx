import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Bug, Download, Eye, RefreshCw } from 'lucide-react';
import { listProjects, type Project } from '../api/projects';
import {
  fetchAuthorizedBlob,
  listProjectReports,
  updateReportStatus,
  type BugReportRecord,
} from '../api/reportsApi';
import { PageHeader } from '../components/layout/PageHeader';
import {
  Badge,
  Button,
  Card,
  CardBody,
  DataTable,
  EmptyState,
  LoadingState,
  Select,
  StatCard,
  useToast,
  type BadgeTone,
  type TableColumn,
} from '../components/ui';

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

export function ReportsPage() {
  const navigate = useNavigate();
  const { showToast } = useToast();

  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number | null>(null);
  const [reports, setReports] = useState<BugReportRecord[]>([]);

  const [moduleFilter, setModuleFilter] = useState('');
  const [severityFilter, setSeverityFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');

  const [loadingInit, setLoadingInit] = useState(true);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadProjects = useCallback(async () => {
    setLoadingInit(true);
    try {
      const list = await listProjects();
      setProjects(list);
      if (list.length > 0) {
        setSelectedProjectId((prev) => prev ?? list[0].id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load projects.');
    } finally {
      setLoadingInit(false);
    }
  }, []);

  const loadReports = useCallback(async (projectId: number) => {
    setError(null);
    try {
      const rows = await listProjectReports(projectId);
      setReports(rows);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load bug reports.');
    }
  }, []);

  useEffect(() => {
    void loadProjects();
  }, [loadProjects]);

  useEffect(() => {
    if (selectedProjectId !== null) {
      void loadReports(selectedProjectId);
    }
  }, [selectedProjectId, loadReports]);

  const filteredReports = useMemo(() => {
    return reports.filter((r) => {
      if (moduleFilter && r.module_type !== moduleFilter) return false;
      if (severityFilter && r.severity !== severityFilter) return false;
      if (statusFilter && r.status !== statusFilter) return false;
      return true;
    });
  }, [reports, moduleFilter, severityFilter, statusFilter]);

  const counts = useMemo(() => {
    let open = 0;
    let ack = 0;
    let resolved = 0;
    for (const r of reports) {
      if (r.status === 'open') open += 1;
      else if (r.status === 'acknowledged') ack += 1;
      else if (r.status === 'resolved') resolved += 1;
    }
    return { open, ack, resolved };
  }, [reports]);

  const handleStatusChange = async (
    reportId: number,
    nextStatus: 'open' | 'acknowledged' | 'resolved',
  ) => {
    try {
      await updateReportStatus(reportId, nextStatus);
      showToast({
        title: 'Status updated',
        message: `Bug #${reportId} marked ${nextStatus}.`,
        variant: 'success',
      });
      if (selectedProjectId !== null) await loadReports(selectedProjectId);
    } catch (err) {
      showToast({
        title: 'Update failed',
        message: err instanceof Error ? err.message : 'Failed to update status.',
        variant: 'error',
      });
    }
  };

  const handleExport = async (format: 'pdf' | 'xlsx' | 'markdown' | 'json') => {
    if (selectedProjectId === null) return;
    setExporting(true);
    try {
      const blob = await fetchAuthorizedBlob(
        `/api/v1/projects/${selectedProjectId}/reports/export?format=${format}`,
      );
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `project_${selectedProjectId}_reports.${format === 'markdown' ? 'md' : format}`;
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
      header: 'Bug Title & Target',
      render: (r) => (
        <div>
          <button
            type="button"
            onClick={() => navigate(`/reports/${r.id}`)}
            className="font-medium text-blue-600 hover:text-blue-700 hover:underline text-left"
          >
            {r.title}
          </button>
          <div className="font-mono text-xs text-slate-500">{r.route_or_endpoint}</div>
        </div>
      ),
    },
    {
      key: 'module',
      header: 'Module',
      render: (r) => (
        <Badge tone={r.module_type === 'frontend' ? 'blue' : 'neutral'}>
          {r.module_type}
        </Badge>
      ),
    },
    {
      key: 'severity',
      header: 'Severity',
      render: (r) => <Badge tone={severityTone(r.severity)}>{r.severity}</Badge>,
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
          <option value="open">open</option>
          <option value="acknowledged">acknowledged</option>
          <option value="resolved">resolved</option>
        </select>
      ),
    },
    {
      key: 'created_at',
      header: 'Reported',
      render: (r) => (
        <span className="text-xs text-slate-500">
          {new Date(r.created_at).toLocaleString()}
        </span>
      ),
    },
    {
      key: 'actions',
      header: 'Details',
      className: 'text-right',
      render: (r) => (
        <Button
          variant="ghost"
          size="sm"
          icon={<Eye className="h-3.5 w-3.5" />}
          onClick={() => navigate(`/reports/${r.id}`)}
        >
          Inspect
        </Button>
      ),
    },
  ];

  if (loadingInit) {
    return <LoadingState title="Loading Reports & Bugs" />;
  }

  return (
    <>
      <PageHeader
        title="Reports & Bug Management"
        description="Inspect confirmed execution failures, screenshots, videos, Playwright traces, logs, and export PDF/Excel reports."
        actions={
          selectedProjectId !== null && (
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
                onClick={() => void loadReports(selectedProjectId)}
              >
                Refresh
              </Button>
            </div>
          )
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
          description="Create a project and execute approved tests to view bug reports."
          icon={<Bug className="h-5 w-5" />}
        />
      ) : (
        <div className="space-y-6">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-4">
            <StatCard label="Total Bugs" value={reports.length} />
            <StatCard label="Open" value={counts.open} />
            <StatCard label="Acknowledged" value={counts.ack} />
            <StatCard label="Resolved" value={counts.resolved} />
          </div>

          <Card>
            <CardBody className="grid grid-cols-1 gap-3 sm:grid-cols-4">
              <Select
                label="Project"
                value={selectedProjectId ? String(selectedProjectId) : ''}
                onChange={(e) => setSelectedProjectId(Number(e.target.value))}
                options={projects.map((p) => ({
                  value: String(p.id),
                  label: `${p.name} (${p.environment_type})`,
                }))}
              />

              <Select
                label="Module"
                value={moduleFilter}
                onChange={(e) => setModuleFilter(e.target.value)}
                options={[
                  { value: '', label: 'All Modules' },
                  { value: 'frontend', label: 'Frontend' },
                  { value: 'backend', label: 'Backend' },
                ]}
              />

              <Select
                label="Severity"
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

              <Select
                label="Bug Status"
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                options={[
                  { value: '', label: 'All Statuses' },
                  { value: 'open', label: 'Open' },
                  { value: 'acknowledged', label: 'Acknowledged' },
                  { value: 'resolved', label: 'Resolved' },
                ]}
              />
            </CardBody>
          </Card>

          <DataTable
            columns={columns}
            data={filteredReports}
            rowKey={(r) => r.id}
            emptyTitle="No confirmed bug reports"
            emptyDescription="Failed test executions will automatically generate bug reports here."
          />
        </div>
      )}
    </>
  );
}
