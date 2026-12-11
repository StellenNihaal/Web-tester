import { Fragment, useCallback, useEffect, useState } from 'react';
import { fetchProjects, type ProjectItem } from '../api/discovery';
import {
  fetchBugReports,
  requestAiExplanation,
  updateBugStatus,
  type BugReportItem,
} from '../api/reports';

export function ReportsPanel() {
  const [projects, setProjects] = useState<ProjectItem[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<number | null>(null);
  const [reports, setReports] = useState<BugReportItem[]>([]);
  const [moduleFilter, setModuleFilter] = useState('');
  const [severityFilter, setSeverityFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [expandedId, setExpandedId] = useState<number | null>(null);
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

  const loadReports = useCallback(async () => {
    if (selectedProjectId === null) {
      setReports([]);
      return;
    }
    try {
      const rows = await fetchBugReports(selectedProjectId, {
        moduleType: moduleFilter || undefined,
        severity: severityFilter || undefined,
        status: statusFilter || undefined,
      });
      setReports(rows);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load bug reports');
    }
  }, [selectedProjectId, moduleFilter, severityFilter, statusFilter]);

  useEffect(() => {
    void loadProjects();
  }, [loadProjects]);

  useEffect(() => {
    void loadReports();
  }, [loadReports]);

  const handleStatusChange = async (
    reportId: number,
    nextStatus: 'open' | 'acknowledged' | 'resolved',
  ) => {
    setError(null);
    try {
      await updateBugStatus(reportId, nextStatus);
      await loadReports();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Status update failed');
    }
  };

  const handleExplain = async (reportId: number) => {
    setError(null);
    try {
      await requestAiExplanation(reportId);
      await loadReports();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Explanation failed');
    }
  };

  return (
    <section className="endpoints-panel" aria-label="Bug Reports and Evidence">
      <div className="endpoints-header">
        <div>
          <h2>Bug Reports & Evidence</h2>
          <p className="subtext">
            Confirmed execution failures with screenshots, videos, Playwright traces, HTTP snapshots, and PDF/Excel exports.
          </p>
        </div>
        <div className="filters-row">
          <select
            aria-label="Reports Project"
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

          <select value={moduleFilter} onChange={(e) => setModuleFilter(e.target.value)}>
            <option value="">All Modules</option>
            <option value="frontend">Frontend</option>
            <option value="backend">Backend</option>
          </select>

          <select value={severityFilter} onChange={(e) => setSeverityFilter(e.target.value)}>
            <option value="">All Severities</option>
            <option value="critical">Critical</option>
            <option value="high">High</option>
            <option value="medium">Medium</option>
            <option value="low">Low</option>
          </select>

          <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
            <option value="">All Statuses</option>
            <option value="open">Open</option>
            <option value="acknowledged">Acknowledged</option>
            <option value="resolved">Resolved</option>
          </select>

          {selectedProjectId !== null && (
            <>
              <a
                className="tab-btn"
                href={`/api/api/v1/projects/${selectedProjectId}/reports/export?format=pdf`}
              >
                Export PDF
              </a>
              <a
                className="tab-btn"
                href={`/api/api/v1/projects/${selectedProjectId}/reports/export?format=xlsx`}
              >
                Export Excel
              </a>
            </>
          )}
        </div>
      </div>

      {error && (
        <div className="error-banner" role="alert">
          {error}
        </div>
      )}

      {reports.length === 0 ? (
        <p className="empty-state">No confirmed bug reports found.</p>
      ) : (
        <div className="table-wrap">
          <table className="endpoints-table">
            <thead>
              <tr>
                <th>Title</th>
                <th>Module</th>
                <th>Severity</th>
                <th>Status</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {reports.map((rep) => {
                const details = rep.details_json || {};
                const screenshotId = details.screenshot_artifact_id as number | null | undefined;
                const videoId = details.video_artifact_id as number | null | undefined;
                const traceId = details.trace_artifact_id as number | null | undefined;
                const explanation = details.ai_assisted_explanation as string | undefined;

                return (
                  <Fragment key={rep.id}>
                    <tr>
                      <td>
                        <div>{rep.title}</div>
                        <div className="subtext mono">{rep.route_or_endpoint}</div>
                      </td>
                      <td><span className="pill">{rep.module_type}</span></td>
                      <td><span className="pill">{rep.severity}</span></td>
                      <td>
                        <select
                          aria-label={`Status for bug ${rep.id}`}
                          value={rep.status}
                          onChange={(e) =>
                            void handleStatusChange(
                              rep.id,
                              e.target.value as 'open' | 'acknowledged' | 'resolved',
                            )
                          }
                        >
                          <option value="open">open</option>
                          <option value="acknowledged">acknowledged</option>
                          <option value="resolved">resolved</option>
                        </select>
                      </td>
                      <td className="filters-row">
                        <button
                          className="link-btn"
                          onClick={() => setExpandedId(expandedId === rep.id ? null : rep.id)}
                        >
                          {expandedId === rep.id ? 'Hide' : 'Evidence'}
                        </button>
                        <button className="link-btn" onClick={() => void handleExplain(rep.id)}>
                          Explain
                        </button>
                      </td>
                    </tr>
                    {expandedId === rep.id && (
                      <tr className="details-row">
                        <td colSpan={5}>
                          <div><strong>Expected:</strong> {rep.expected_result}</div>
                          <div><strong>Actual:</strong> {rep.actual_result}</div>
                          {explanation && (
                            <div className="success-banner" style={{ marginTop: '0.5rem' }}>
                              <strong>AI-Assisted Explanation:</strong> {explanation}
                            </div>
                          )}
                          {screenshotId && (
                            <div style={{ marginTop: '0.75rem' }}>
                              <strong>Screenshot:</strong>
                              <div>
                                <img
                                  src={`/api/api/v1/evidence/${screenshotId}`}
                                  alt={`Screenshot for bug ${rep.id}`}
                                  style={{ maxWidth: '100%', maxHeight: '300px', borderRadius: '8px', marginTop: '0.35rem' }}
                                />
                              </div>
                            </div>
                          )}
                          <div className="filters-row" style={{ marginTop: '0.5rem' }}>
                            {videoId && (
                              <a className="link-btn" href={`/api/api/v1/evidence/${videoId}`} target="_blank" rel="noreferrer">
                                View Video Recording
                              </a>
                            )}
                            {traceId && (
                              <a className="link-btn" href={`/api/api/v1/evidence/${traceId}`}>
                                Download Playwright Trace
                              </a>
                            )}
                          </div>
                          <pre>{JSON.stringify(details, null, 2)}</pre>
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
