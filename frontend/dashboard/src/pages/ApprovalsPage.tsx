import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { CheckCircle2, CheckSquare, Eye, Search, XCircle } from 'lucide-react';
import {
  approveTestCaseById,
  batchApproveTestCases,
  listReviewTestCases,
  rejectTestCaseById,
} from '../api/approvals';
import { listProjects, type Project } from '../api/projects';
import type { TestCaseRecord } from '../api/testGeneration';
import { PageHeader } from '../components/layout/PageHeader';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  Checkbox,
  DataTable,
  EmptyState,
  Input,
  LoadingState,
  Modal,
  Select,
  Textarea,
  useToast,
  type BadgeTone,
  type TableColumn,
} from '../components/ui';

function approvalTone(status: string): BadgeTone {
  switch (status) {
    case 'approved':
      return 'green';
    case 'pending':
      return 'amber';
    case 'invalidated':
      return 'blue';
    case 'rejected':
      return 'red';
    default:
      return 'neutral';
  }
}

export function ApprovalsPage() {
  const navigate = useNavigate();
  const { showToast } = useToast();

  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number | null>(null);
  const [cases, setCases] = useState<TestCaseRecord[]>([]);

  const [moduleFilter, setModuleFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [search, setSearch] = useState('');
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [confirmDestructive, setConfirmDestructive] = useState(false);

  const [rejectingCase, setRejectingCase] = useState<TestCaseRecord | null>(null);
  const [rejectReason, setRejectReason] = useState('');

  const [loadingInit, setLoadingInit] = useState(true);
  const [busy, setBusy] = useState(false);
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

  const loadCases = useCallback(async (projectId: number) => {
    setError(null);
    try {
      const rows = await listReviewTestCases(projectId);
      setCases(rows);
      setSelectedIds([]);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load test cases.');
    }
  }, []);

  useEffect(() => {
    void loadProjects();
  }, [loadProjects]);

  useEffect(() => {
    if (selectedProjectId !== null) {
      void loadCases(selectedProjectId);
    }
  }, [selectedProjectId, loadCases]);

  const filteredCases = useMemo(() => {
    const q = search.trim().toLowerCase();
    return cases.filter((tc) => {
      if (moduleFilter && tc.module_type !== moduleFilter) return false;
      if (statusFilter && tc.approval_status !== statusFilter) return false;
      if (!q) return true;
      const code = tc.structured_definition?.test_case_id ?? '';
      return (
        tc.title.toLowerCase().includes(q) ||
        tc.target_identifier.toLowerCase().includes(q) ||
        code.toLowerCase().includes(q)
      );
    });
  }, [cases, moduleFilter, statusFilter, search]);

  const approvalHistory = useMemo(
    () =>
      cases
        .filter((tc) => tc.approval_status !== 'pending')
        .sort(
          (a, b) =>
            new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime(),
        ),
    [cases],
  );

  const handleApprove = async (tc: TestCaseRecord) => {
    setBusy(true);
    setError(null);
    try {
      const updated = await approveTestCaseById(tc.id, confirmDestructive);
      showToast({
        title: 'Test case approved',
        message: `Approved ${updated.structured_definition?.test_case_id ?? `#${updated.id}`} (v${updated.version}).`,
        variant: 'success',
      });
      if (selectedProjectId !== null) await loadCases(selectedProjectId);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Approval failed.';
      setError(msg);
      showToast({ title: 'Approval failed', message: msg, variant: 'error' });
    } finally {
      setBusy(false);
    }
  };

  const handleConfirmReject = async () => {
    if (!rejectingCase) return;
    setBusy(true);
    setError(null);
    try {
      await rejectTestCaseById(rejectingCase.id, rejectReason);
      showToast({
        title: 'Test case rejected',
        message: `Rejected ${rejectingCase.structured_definition?.test_case_id ?? `#${rejectingCase.id}`}.`,
        variant: 'info',
      });
      setRejectingCase(null);
      setRejectReason('');
      if (selectedProjectId !== null) await loadCases(selectedProjectId);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Rejection failed.';
      setError(msg);
    } finally {
      setBusy(false);
    }
  };

  const handleBatchApprove = async () => {
    if (selectedProjectId === null || selectedIds.length === 0) return;
    setBusy(true);
    setError(null);
    try {
      const res = await batchApproveTestCases(
        selectedProjectId,
        selectedIds,
        confirmDestructive,
      );
      showToast({
        title: 'Batch approved',
        message: `Approved ${res.approved_count} test case(s).`,
        variant: 'success',
      });
      await loadCases(selectedProjectId);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Batch approval failed.';
      setError(msg);
      showToast({ title: 'Batch approval failed', message: msg, variant: 'error' });
    } finally {
      setBusy(false);
    }
  };

  const visibleIds = useMemo(() => filteredCases.map((tc) => tc.id), [filteredCases]);
  const allVisibleSelected =
    visibleIds.length > 0 && visibleIds.every((id) => selectedIds.includes(id));

  const handleToggleSelectAll = () => {
    if (allVisibleSelected) {
      const visibleSet = new Set(visibleIds);
      setSelectedIds((prev) => prev.filter((id) => !visibleSet.has(id)));
    } else {
      setSelectedIds((prev) => Array.from(new Set([...prev, ...visibleIds])));
    }
  };

  const columns: TableColumn<TestCaseRecord>[] = [
    {
      key: 'select',
      header: (
        <input
          type="checkbox"
          aria-label="Select all visible test cases"
          title={allVisibleSelected ? 'Deselect all' : 'Select all'}
          checked={allVisibleSelected}
          disabled={visibleIds.length === 0}
          onChange={handleToggleSelectAll}
        />
      ),
      render: (tc) => (
        <input
          type="checkbox"
          aria-label={`Select ${tc.title}`}
          checked={selectedIds.includes(tc.id)}
          onChange={(e) =>
            setSelectedIds((prev) =>
              e.target.checked ? [...prev, tc.id] : prev.filter((id) => id !== tc.id),
            )
          }
        />
      ),
    },
    {
      key: 'id',
      header: 'Test ID',
      render: (tc) => (
        <span className="font-mono text-xs font-semibold text-slate-900">
          {tc.structured_definition?.test_case_id ?? `#${tc.id}`}
        </span>
      ),
    },
    {
      key: 'title',
      header: 'Title & Target',
      render: (tc) => (
        <div>
          <button
            type="button"
            onClick={() => navigate(`/test-cases/${tc.id}`)}
            className="font-medium text-blue-600 hover:text-blue-700 hover:underline text-left"
          >
            {tc.title}
          </button>
          <div className="font-mono text-xs text-slate-500">{tc.target_identifier}</div>
          {tc.is_destructive && <Badge tone="red">Destructive</Badge>}
        </div>
      ),
    },
    {
      key: 'module',
      header: 'Module',
      render: (tc) => (
        <Badge tone={tc.module_type === 'frontend' ? 'blue' : 'neutral'}>
          {tc.module_type}
        </Badge>
      ),
    },
    {
      key: 'priority',
      header: 'Priority',
      render: (tc) => (
        <Badge tone="neutral">{tc.structured_definition?.priority ?? 'P2'}</Badge>
      ),
    },
    {
      key: 'version',
      header: 'Version',
      render: (tc) => <span className="font-mono text-xs">v{tc.version}</span>,
    },
    {
      key: 'status',
      header: 'Approval Status',
      render: (tc) => (
        <Badge tone={approvalTone(tc.approval_status)}>{tc.approval_status}</Badge>
      ),
    },
    {
      key: 'actions',
      header: 'Actions',
      className: 'text-right',
      render: (tc) => (
        <div className="inline-flex items-center justify-end gap-1">
          <Button
            variant="ghost"
            size="sm"
            icon={<Eye className="h-3.5 w-3.5" />}
            onClick={() => navigate(`/test-cases/${tc.id}`)}
          >
            Review
          </Button>
          <Button
            variant="ghost"
            size="sm"
            disabled={busy || tc.approval_status === 'approved'}
            icon={<CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />}
            onClick={() => void handleApprove(tc)}
          >
            Approve
          </Button>
          <Button
            variant="ghost"
            size="sm"
            disabled={busy}
            icon={<XCircle className="h-3.5 w-3.5 text-red-600" />}
            onClick={() => {
              setRejectingCase(tc);
              setRejectReason('');
            }}
          >
            Reject
          </Button>
        </div>
      ),
    },
  ];

  if (loadingInit) {
    return <LoadingState title="Loading Test Review & Approvals" />;
  }

  return (
    <>
      <PageHeader
        title="Test Review & Approvals"
        description="Review, edit, approve, or reject generated test cases. Only approved versions can enter the execution queue."
        actions={
          projects.length > 0 && (
            <div className="w-60">
              <Select
                aria-label="Project"
                value={selectedProjectId ? String(selectedProjectId) : ''}
                onChange={(e) => setSelectedProjectId(Number(e.target.value))}
                options={projects.map((p) => ({
                  value: String(p.id),
                  label: `${p.name} (${p.environment_type})`,
                }))}
              />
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
          description="Create a project and generate test cases before reviewing approvals."
          icon={<CheckSquare className="h-5 w-5" />}
        />
      ) : (
        <div className="space-y-6">
          <Card>
            <CardBody className="flex flex-wrap items-center justify-between gap-4">
              <div className="grid flex-1 grid-cols-1 gap-3 sm:grid-cols-3">
                <div className="relative">
                  <Input
                    aria-label="Search test cases"
                    placeholder="Search ID, title, or target..."
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                    className="pl-9"
                  />
                  <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
                </div>

                <Select
                  aria-label="Filter by module"
                  value={moduleFilter}
                  onChange={(e) => setModuleFilter(e.target.value)}
                  options={[
                    { value: '', label: 'All Modules' },
                    { value: 'frontend', label: 'Frontend' },
                    { value: 'backend', label: 'Backend' },
                  ]}
                />

                <Select
                  aria-label="Filter by approval status"
                  value={statusFilter}
                  onChange={(e) => setStatusFilter(e.target.value)}
                  options={[
                    { value: '', label: 'All Statuses' },
                    { value: 'pending', label: 'Pending' },
                    { value: 'approved', label: 'Approved' },
                    { value: 'invalidated', label: 'Invalidated' },
                    { value: 'rejected', label: 'Rejected' },
                  ]}
                />
              </div>

              <div className="flex flex-wrap items-center gap-3">
                <Checkbox
                  label="Confirm destructive"
                  checked={confirmDestructive}
                  onChange={(e) => setConfirmDestructive(e.target.checked)}
                />
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={visibleIds.length === 0}
                  onClick={handleToggleSelectAll}
                >
                  {allVisibleSelected ? 'Deselect All' : 'Select All'}
                </Button>
                <Button
                  variant="primary"
                  size="sm"
                  loading={busy}
                  disabled={selectedIds.length === 0}
                  onClick={() => void handleBatchApprove()}
                >
                  Batch Approve ({selectedIds.length})
                </Button>
              </div>
            </CardBody>
          </Card>

          <DataTable
            columns={columns}
            data={filteredCases}
            rowKey={(tc) => tc.id}
            emptyTitle="No test cases match your filters"
            emptyDescription="Generate test cases from the Test Cases page or adjust filters."
          />

          <Card>
            <CardHeader
              title="Approval History"
              description="Recent approvals, invalidations, and rejections for this project."
            />
            <CardBody className="divide-y divide-slate-100 py-2">
              {approvalHistory.length === 0 ? (
                <p className="py-3 text-xs text-slate-500">
                  No approval or rejection actions recorded yet.
                </p>
              ) : (
                approvalHistory.slice(0, 10).map((tc) => (
                  <div
                    key={tc.id}
                    className="flex flex-wrap items-center justify-between gap-2 py-2.5 text-xs"
                  >
                    <div className="flex items-center gap-2">
                      <Badge tone={approvalTone(tc.approval_status)}>{tc.approval_status}</Badge>
                      <span className="font-mono font-semibold text-slate-900">
                        {tc.structured_definition?.test_case_id ?? `#${tc.id}`} (v{tc.version})
                      </span>
                      <span className="text-slate-700">{tc.title}</span>
                    </div>
                    <div className="text-slate-500">
                      {tc.approval_status === 'approved' && tc.approved_at
                        ? `Approved by User #${tc.approved_by ?? '—'} · ${new Date(tc.approved_at).toLocaleString()}`
                        : tc.approval_status === 'rejected'
                          ? `Reason: ${tc.rejection_reason ?? 'None provided'}`
                          : `Updated ${new Date(tc.updated_at).toLocaleString()}`}
                    </div>
                  </div>
                ))
              )}
            </CardBody>
          </Card>
        </div>
      )}

      <Modal
        open={Boolean(rejectingCase)}
        onClose={() => setRejectingCase(null)}
        title="Reject Test Case"
        description={rejectingCase?.title}
        footer={
          <>
            <Button variant="secondary" onClick={() => setRejectingCase(null)} disabled={busy}>
              Cancel
            </Button>
            <Button variant="danger" onClick={() => void handleConfirmReject()} loading={busy}>
              Reject Test Case
            </Button>
          </>
        }
      >
        <Textarea
          label="Rejection Reason (Optional)"
          rows={3}
          placeholder="Explain why this test case should not be executed..."
          value={rejectReason}
          onChange={(e) => setRejectReason(e.target.value)}
        />
      </Modal>
    </>
  );
}
