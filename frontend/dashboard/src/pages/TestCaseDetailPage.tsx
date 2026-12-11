import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft, CheckCircle2, Pencil, Save, ShieldAlert, XCircle } from 'lucide-react';
import {
  approveTestCaseById,
  getTestCaseById,
  rejectTestCaseById,
  updateTestCaseById,
} from '../api/approvals';
import type { TestCaseRecord } from '../api/testGeneration';
import { PageHeader } from '../components/layout/PageHeader';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  Checkbox,
  EmptyState,
  Input,
  LoadingState,
  Select,
  Textarea,
  useToast,
} from '../components/ui';

export function TestCaseDetailPage() {
  const { testCaseId } = useParams<{ testCaseId: string }>();
  const navigate = useNavigate();
  const { showToast } = useToast();

  const [testCase, setTestCase] = useState<TestCaseRecord | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [confirmDestructive, setConfirmDestructive] = useState(false);

  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [priority, setPriority] = useState('P2');
  const [severity, setSeverity] = useState('medium');
  const [expectedResult, setExpectedResult] = useState('');
  const [structuredJson, setStructuredJson] = useState('');

  const syncForm = (tc: TestCaseRecord) => {
    setTitle(tc.title);
    setDescription(tc.description);
    setPriority(String(tc.structured_definition?.priority ?? 'P2'));
    setSeverity(tc.severity);
    setExpectedResult(tc.expected_result);
    setStructuredJson(JSON.stringify(tc.structured_definition, null, 2));
  };

  const loadDetail = useCallback(async () => {
    const id = Number(testCaseId);
    if (!id) {
      setError('Invalid test case ID.');
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const tc = await getTestCaseById(id);
      setTestCase(tc);
      syncForm(tc);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load test case.');
    } finally {
      setLoading(false);
    }
  }, [testCaseId]);

  useEffect(() => {
    void loadDetail();
  }, [loadDetail]);

  const handleSave = async (e: FormEvent) => {
    e.preventDefault();
    if (!testCase) return;
    setError(null);

    let parsedDef: Record<string, unknown>;
    try {
      parsedDef = JSON.parse(structuredJson) as Record<string, unknown>;
    } catch {
      setError('Structured definition must be valid JSON.');
      return;
    }

    setBusy(true);
    try {
      const updated = await updateTestCaseById(testCase.id, {
        title: title.trim(),
        description: description.trim(),
        priority,
        severity,
        expected_result: expectedResult.trim(),
        structured_definition: parsedDef,
      });
      setTestCase(updated);
      syncForm(updated);
      setEditing(false);
      showToast({
        title: `Saved v${updated.version}`,
        message:
          updated.approval_status === 'invalidated'
            ? 'Previous approval was invalidated and requires re-approval.'
            : 'Test case updated.',
        variant: updated.approval_status === 'invalidated' ? 'warning' : 'success',
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to update test case.');
    } finally {
      setBusy(false);
    }
  };

  const handleApprove = async () => {
    if (!testCase) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await approveTestCaseById(testCase.id, confirmDestructive);
      setTestCase(updated);
      showToast({
        title: 'Approved',
        message: `Version v${updated.version} is now eligible for execution.`,
        variant: 'success',
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Approval failed.');
    } finally {
      setBusy(false);
    }
  };

  const handleReject = async () => {
    if (!testCase) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await rejectTestCaseById(testCase.id, 'Rejected in test case review');
      setTestCase(updated);
      showToast({ title: 'Rejected', message: 'Test case marked rejected.', variant: 'info' });
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Rejection failed.');
    } finally {
      setBusy(false);
    }
  };

  if (loading) {
    return <LoadingState title="Loading Test Case Details" />;
  }

  if (!testCase) {
    return (
      <>
        <PageHeader
          title="Test Case Details"
          actions={
            <Button
              variant="secondary"
              size="sm"
              icon={<ArrowLeft className="h-3.5 w-3.5" />}
              onClick={() => navigate('/approvals')}
            >
              Back to Approvals
            </Button>
          }
        />
        <EmptyState title="Test case not found" description={error ?? 'Unavailable.'} />
      </>
    );
  }

  const isExecutable = testCase.approval_status === 'approved';

  return (
    <>
      <PageHeader
        title={testCase.title}
        description={testCase.target_identifier}
        badge={
          <div className="flex items-center gap-2">
            <Badge tone="neutral">v{testCase.version}</Badge>
            <Badge
              tone={
                testCase.approval_status === 'approved'
                  ? 'green'
                  : testCase.approval_status === 'pending'
                    ? 'amber'
                    : testCase.approval_status === 'invalidated'
                      ? 'blue'
                      : 'red'
              }
            >
              {testCase.approval_status}
            </Badge>
          </div>
        }
        actions={
          <>
            <Button
              variant="secondary"
              size="sm"
              icon={<ArrowLeft className="h-3.5 w-3.5" />}
              onClick={() => navigate('/approvals')}
            >
              Back
            </Button>
            <Button
              variant="secondary"
              size="sm"
              icon={<Pencil className="h-3.5 w-3.5" />}
              onClick={() => setEditing((v) => !v)}
            >
              {editing ? 'Cancel Edit' : 'Edit'}
            </Button>
            <Button
              variant="primary"
              size="sm"
              loading={busy}
              disabled={isExecutable}
              icon={<CheckCircle2 className="h-3.5 w-3.5" />}
              onClick={() => void handleApprove()}
            >
              Approve v{testCase.version}
            </Button>
            <Button
              variant="danger"
              size="sm"
              loading={busy}
              icon={<XCircle className="h-3.5 w-3.5" />}
              onClick={() => void handleReject()}
            >
              Reject
            </Button>
          </>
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

      <div
        className={`mb-6 flex items-center justify-between rounded-xl border px-4 py-3 text-xs ${
          isExecutable
            ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
            : 'border-amber-200 bg-amber-50 text-amber-800'
        }`}
      >
        <div className="flex items-center gap-2">
          <ShieldAlert className="h-4 w-4 shrink-0" />
          <span>
            {isExecutable
              ? `Version v${testCase.version} is approved and eligible for Playwright execution.`
              : `Execution blocked: status is "${testCase.approval_status}". Only approved versions can be executed.`}
          </span>
        </div>
        {testCase.is_destructive && (
          <Checkbox
            label="Confirm destructive"
            checked={confirmDestructive}
            onChange={(e) => setConfirmDestructive(e.target.checked)}
          />
        )}
      </div>

      {editing ? (
        <Card>
          <CardHeader
            title="Edit Test Case"
            description={
              isExecutable
                ? 'Warning: Saving changes to an approved test case will increment the version and invalidate the previous approval.'
                : 'Modify fields and structured JSON definition.'
            }
          />
          <CardBody>
            <form onSubmit={(e) => void handleSave(e)} className="space-y-4">
              <Input label="Title" value={title} onChange={(e) => setTitle(e.target.value)} />
              <Textarea
                label="Description"
                rows={2}
                value={description}
                onChange={(e) => setDescription(e.target.value)}
              />
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <Select
                  label="Priority"
                  value={priority}
                  onChange={(e) => setPriority(e.target.value)}
                  options={[
                    { value: 'P0', label: 'P0 (Critical)' },
                    { value: 'P1', label: 'P1 (High)' },
                    { value: 'P2', label: 'P2 (Medium)' },
                    { value: 'P3', label: 'P3 (Low)' },
                  ]}
                />
                <Select
                  label="Severity"
                  value={severity}
                  onChange={(e) => setSeverity(e.target.value)}
                  options={[
                    { value: 'critical', label: 'Critical' },
                    { value: 'high', label: 'High' },
                    { value: 'medium', label: 'Medium' },
                    { value: 'low', label: 'Low' },
                  ]}
                />
              </div>
              <Textarea
                label="Expected Result"
                rows={2}
                value={expectedResult}
                onChange={(e) => setExpectedResult(e.target.value)}
              />
              <Textarea
                label="Structured Definition (JSON)"
                rows={10}
                value={structuredJson}
                onChange={(e) => setStructuredJson(e.target.value)}
                className="font-mono text-xs"
              />
              <div className="flex justify-end gap-2">
                <Button variant="secondary" onClick={() => setEditing(false)}>
                  Cancel
                </Button>
                <Button type="submit" loading={busy} icon={<Save className="h-4 w-4" />}>
                  Save Changes
                </Button>
              </div>
            </form>
          </CardBody>
        </Card>
      ) : (
        <div className="space-y-6">
          <Card>
            <CardHeader title="Test Case Metadata & Reviewer Info" />
            <CardBody>
              <dl className="grid grid-cols-1 gap-4 text-sm sm:grid-cols-3">
                <div>
                  <dt className="text-xs uppercase text-slate-500">Test Case ID</dt>
                  <dd className="mt-1 font-mono font-semibold">
                    {testCase.structured_definition?.test_case_id ?? `#${testCase.id}`}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs uppercase text-slate-500">Priority / Severity</dt>
                  <dd className="mt-1">
                    {testCase.structured_definition?.priority ?? 'P2'} · {testCase.severity}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs uppercase text-slate-500">Reviewer Info</dt>
                  <dd className="mt-1 text-slate-700">
                    {testCase.approved_at
                      ? `Approved by User #${testCase.approved_by ?? '—'} on ${new Date(testCase.approved_at).toLocaleString()}`
                      : testCase.rejection_reason
                        ? `Rejected: ${testCase.rejection_reason}`
                        : 'Pending review'}
                  </dd>
                </div>
              </dl>
            </CardBody>
          </Card>

          <Card>
            <CardHeader title="Expected Result & Test Steps" />
            <CardBody className="space-y-4 text-sm">
              <div>
                <h4 className="text-xs font-semibold uppercase text-slate-500">Expected Result</h4>
                <p className="mt-1 text-slate-800">{testCase.expected_result}</p>
              </div>
              <div>
                <h4 className="text-xs font-semibold uppercase text-slate-500 mb-1">
                  Structured Steps / Request Definition
                </h4>
                <pre className="max-h-96 overflow-auto rounded-lg border border-slate-200 bg-slate-50 p-4 font-mono text-xs text-slate-800">
                  {JSON.stringify(testCase.structured_definition, null, 2)}
                </pre>
              </div>
            </CardBody>
          </Card>
        </div>
      )}
    </>
  );
}
