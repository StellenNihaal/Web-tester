import { Fragment, useCallback, useEffect, useState } from 'react';
import { fetchProjects, type ProjectItem } from '../api/discovery';
import {
  approveTestCase,
  batchApproveTestCases,
  fetchTestCases,
  rejectTestCase,
  updateTestCase,
  type TestCaseItem,
} from '../api/testCases';

interface Props {
  moduleType: 'frontend' | 'backend';
  title: string;
}

export function TestCasesModulePanel({ moduleType, title }: Props) {
  const [projects, setProjects] = useState<ProjectItem[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number | null>(null);
  const [cases, setCases] = useState<TestCaseItem[]>([]);
  const [statusFilter, setStatusFilter] = useState<string>('');
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editTitle, setEditTitle] = useState<string>('');
  const [editExpected, setEditExpected] = useState<string>('');
  const [editJson, setEditJson] = useState<string>('');
  const [confirmDestructive, setConfirmDestructive] = useState<boolean>(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadProjects = useCallback(async () => {
    try {
      const list = await fetchProjects();
      setProjects(list);
      if (list.length > 0 && selectedProjectId === null) {
        setSelectedProjectId(list[0].id);
      }
    } catch {
      // Non-fatal
    }
  }, [selectedProjectId]);

  const loadCases = useCallback(async () => {
    if (selectedProjectId === null) {
      setCases([]);
      return;
    }
    try {
      const rows = await fetchTestCases(
        selectedProjectId,
        moduleType,
        statusFilter || undefined,
      );
      setCases(rows);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load test cases');
    }
  }, [selectedProjectId, moduleType, statusFilter]);

  useEffect(() => {
    void loadProjects();
  }, [loadProjects]);

  useEffect(() => {
    void loadCases();
  }, [loadCases]);

  const toggleSelect = (id: number) => {
    setSelectedIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id],
    );
  };

  const handlePriorityChange = async (tc: TestCaseItem, priority: string) => {
    setError(null);
    setMessage(null);
    try {
      const updated = await updateTestCase(tc.id, { priority });
      setMessage(
        updated.approval_status === 'invalidated'
          ? `Updated priority to ${priority}; previous approval was invalidated (v${updated.version}).`
          : `Updated priority to ${priority} (v${updated.version}).`,
      );
      await loadCases();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Priority update failed');
    }
  };

  const startEdit = (tc: TestCaseItem) => {
    setEditingId(tc.id);
    setEditTitle(tc.title);
    setEditExpected(tc.expected_result);
    setEditJson(JSON.stringify(tc.structured_definition, null, 2));
  };

  const handleSaveEdit = async (tc: TestCaseItem) => {
    setError(null);
    setMessage(null);
    try {
      const parsedDef = JSON.parse(editJson) as Record<string, unknown>;
      const updated = await updateTestCase(tc.id, {
        title: editTitle,
        expected_result: editExpected,
        structured_definition: parsedDef,
      });
      setEditingId(null);
      setMessage(
        updated.approval_status === 'invalidated'
          ? `Saved v${updated.version}. Prior approval was invalidated and requires re-approval.`
          : `Saved v${updated.version}.`,
      );
      await loadCases();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Save failed');
    }
  };

  const handleApprove = async (tc: TestCaseItem) => {
    setError(null);
    setMessage(null);
    try {
      await approveTestCase(tc.id, confirmDestructive);
      setMessage(`Approved test case #${tc.id} (v${tc.version}).`);
      await loadCases();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Approval failed');
    }
  };

  const handleReject = async (tc: TestCaseItem) => {
    setError(null);
    setMessage(null);
    try {
      await rejectTestCase(tc.id, 'Rejected during review');
      setMessage(`Rejected test case #${tc.id}.`);
      await loadCases();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Reject failed');
    }
  };

  const handleBatchApprove = async () => {
    if (selectedProjectId === null || selectedIds.length === 0) return;
    setError(null);
    setMessage(null);
    try {
      const res = await batchApproveTestCases(selectedProjectId, selectedIds, confirmDestructive);
      setSelectedIds([]);
      setMessage(`Batch approved ${res.approved_count} ${moduleType} test case(s).`);
      await loadCases();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Batch approval failed');
    }
  };

  return (
    <section className="endpoints-panel" aria-label={title}>
      <div className="endpoints-header">
        <div>
          <h2>{title}</h2>
          <p className="subtext">
            Review steps, edit definitions, manage versioned approvals, and inspect destructive flags.
          </p>
        </div>
        <div className="filters-row">
          <select
            aria-label={`${title} Project`}
            value={selectedProjectId ?? ''}
            onChange={(e) => setSelectedProjectId(e.target.value ? Number(e.target.value) : null)}
          >
            {projects.length === 0 ? (
              <option value="">No projects yet</option>
            ) : (
              projects.map((p) => (
                <option key={p.id} value={p.id}>
                  #{p.id} — {p.name}
                </option>
              ))
            )}
          </select>

          <select
            aria-label={`${title} Status Filter`}
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
          >
            <option value="">All Statuses</option>
            <option value="pending">Pending</option>
            <option value="approved">Approved</option>
            <option value="invalidated">Invalidated</option>
            <option value="rejected">Rejected</option>
          </select>

          <label className="checkbox-inline">
            <input
              type="checkbox"
              checked={confirmDestructive}
              onChange={(e) => setConfirmDestructive(e.target.checked)}
            />
            Confirm destructive
          </label>

          <button
            className="refresh-btn"
            disabled={selectedIds.length === 0}
            onClick={() => void handleBatchApprove()}
          >
            Approve Selected ({selectedIds.length})
          </button>
        </div>
      </div>

      {message && <div className="success-banner">{message}</div>}
      {error && (
        <div className="error-banner" role="alert">
          {error}
        </div>
      )}

      {cases.length === 0 ? (
        <p className="empty-state">No {moduleType} test cases found.</p>
      ) : (
        <div className="table-wrap">
          <table className="endpoints-table">
            <thead>
              <tr>
                <th>Sel</th>
                <th>Title</th>
                <th>Priority</th>
                <th>Version</th>
                <th>Status</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {cases.map((tc) => {
                const priority = String(tc.structured_definition?.priority ?? 'P2');
                return (
                  <Fragment key={tc.id}>
                    <tr>
                      <td>
                        <input
                          type="checkbox"
                          checked={selectedIds.includes(tc.id)}
                          onChange={() => toggleSelect(tc.id)}
                        />
                      </td>
                      <td>
                        <div>{tc.title}</div>
                        <div className="subtext mono">{tc.target_identifier}</div>
                        {tc.is_destructive && <span className="method-badge method-delete">DESTRUCTIVE</span>}
                      </td>
                      <td>
                        <select
                          aria-label={`Priority for ${tc.id}`}
                          value={priority}
                          onChange={(e) => void handlePriorityChange(tc, e.target.value)}
                        >
                          <option value="P0">P0</option>
                          <option value="P1">P1</option>
                          <option value="P2">P2</option>
                          <option value="P3">P3</option>
                        </select>
                      </td>
                      <td>v{tc.version}</td>
                      <td>
                        <span className="pill">{tc.approval_status}</span>
                      </td>
                      <td className="filters-row">
                        <button className="link-btn" onClick={() => setExpandedId(expandedId === tc.id ? null : tc.id)}>
                          {expandedId === tc.id ? 'Hide' : 'Steps'}
                        </button>
                        <button className="link-btn" onClick={() => startEdit(tc)}>Edit</button>
                        <button className="link-btn" onClick={() => void handleApprove(tc)}>Approve</button>
                        <button className="link-btn" onClick={() => void handleReject(tc)}>Reject</button>
                      </td>
                    </tr>
                    {expandedId === tc.id && (
                      <tr className="details-row">
                        <td colSpan={6}>
                          <div><strong>Expected Result:</strong> {tc.expected_result}</div>
                          <pre>{JSON.stringify(tc.structured_definition, null, 2)}</pre>
                        </td>
                      </tr>
                    )}
                    {editingId === tc.id && (
                      <tr className="details-row">
                        <td colSpan={6}>
                          <div className="import-box">
                            <input value={editTitle} onChange={(e) => setEditTitle(e.target.value)} />
                            <input value={editExpected} onChange={(e) => setEditExpected(e.target.value)} />
                            <textarea rows={6} value={editJson} onChange={(e) => setEditJson(e.target.value)} />
                            <div className="filters-row">
                              <button className="refresh-btn" onClick={() => void handleSaveEdit(tc)}>Save Changes</button>
                              <button className="tab-btn" onClick={() => setEditingId(null)}>Cancel</button>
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
    </section>
  );
}
