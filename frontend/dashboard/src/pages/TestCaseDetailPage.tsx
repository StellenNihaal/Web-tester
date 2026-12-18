import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { useLocation, useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft, CheckCircle2, Pencil, Save, XCircle } from 'lucide-react';
import {
  approveTestCaseById,
  getTestCaseById,
  rejectTestCaseById,
  updateTestCaseById,
} from '../api/approvals';
import type { TestCaseRecord } from '../api/testGeneration';
import { formatDateTime } from '../components/dateTime';
import { PageHeader } from '../components/layout/PageHeader';
import { PlainSteps } from '../components/testing/PlainSteps';
import { plainTitle, testStatus } from '../components/testing/grouping';
import { moduleFromPath, testingPath } from '../components/testing/testingPaths';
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
  MoreOptions,
  Notice,
  Select,
  Textarea,
  useToast,
} from '../components/ui';

export function TestCaseDetailPage() {
  const { testCaseId } = useParams<{ testCaseId: string }>();
  const navigate = useNavigate();
  const { pathname } = useLocation();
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
  const [destructive, setDestructive] = useState('no');

  const syncForm = (tc: TestCaseRecord) => {
    setTitle(tc.title);
    setDescription(tc.description);
    setPriority(String(tc.structured_definition?.priority ?? 'P2'));
    setSeverity(tc.severity);
    setDestructive(tc.is_destructive ? 'yes' : 'no');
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
        is_destructive: destructive === 'yes',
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
            ? 'The new version runs the next time you click Execute.'
            : 'Test case updated.',
        variant: 'success',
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
        title: 'Test can be used again',
        message: 'You can execute it under Test Cases.',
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
              onClick={() => navigate(testingPath(moduleFromPath(pathname), 'test-cases'))}
            >
              Back to Test Cases
            </Button>
          }
        />
        <EmptyState title="Test case not found" description={error ?? 'Unavailable.'} />
      </>
    );
  }

  const isRejected = testCase.approval_status === 'rejected';

  return (
    <>
      <PageHeader
        title={plainTitle(testCase.title)}
        description={testCase.target_identifier}
        badge={
          <div className="flex items-center gap-2">
            <Badge tone="neutral">v{testCase.version}</Badge>
            <Badge tone={testCase.is_destructive ? 'red' : 'green'}>
              {testCase.is_destructive ? 'Destructive' : 'Not destructive'}
            </Badge>
            <Badge tone={testStatus(testCase.approval_status).tone}>
              {testStatus(testCase.approval_status).label}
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
                navigate(testingPath(testCase.module_type, 'test-cases', { projectId: testCase.project_id }))
              }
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
            {isRejected ? (
              <Button
                variant="primary"
                size="sm"
                loading={busy}
                icon={<CheckCircle2 className="h-3.5 w-3.5" />}
                onClick={() => void handleApprove()}
              >
                Use this test again
              </Button>
            ) : (
              <Button
                variant="danger-quiet"
                size="sm"
                loading={busy}
                icon={<XCircle className="h-3.5 w-3.5" />}
                onClick={() => void handleReject()}
              >
                Reject
              </Button>
            )}
          </>
        }
      />

      {error && (
        <Notice tone="error" className="mb-5">
          {error}
        </Notice>
      )}

      <Notice tone={isRejected ? 'warning' : 'info'} className="mb-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <span>
            {isRejected
              ? 'This test is rejected and cannot be executed.'
              : 'This test runs when you tick it under Test Cases and click Execute.'}
          </span>
          {isRejected && testCase.is_destructive && (
            <Checkbox
              label="It may change data on the website"
              checked={confirmDestructive}
              onChange={(e) => setConfirmDestructive(e.target.checked)}
            />
          )}
        </div>
      </Notice>

      {editing ? (
        <Card>
          <CardHeader
            title="Edit Test Case"
            description={
              'Saving makes a new version. It runs the next time you click Execute.'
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
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                <Select
                  label="Destructive"
                  value={destructive}
                  onChange={(e) => setDestructive(e.target.value)}
                  options={[
                    { value: 'no', label: 'No, it changes nothing' },
                    { value: 'yes', label: 'Yes, it changes data' },
                  ]}
                />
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
              <MoreOptions label="Steps of the test, for technical users">
                <Textarea
                  label="Structured Definition (JSON)"
                  rows={10}
                  value={structuredJson}
                  onChange={(e) => setStructuredJson(e.target.value)}
                  className="font-mono text-xs"
                />
              </MoreOptions>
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
            <CardHeader title="The test in plain words" />
            <CardBody className="space-y-4 text-sm">
              <div>
                <h4 className="text-xs font-semibold text-slate-500">What should happen</h4>
                <p className="mt-1 text-slate-800">{testCase.expected_result}</p>
              </div>
              <div>
                <h4 className="mb-1 text-xs font-semibold text-slate-500">What this test does</h4>
                <PlainSteps testCase={testCase} />
              </div>
            </CardBody>
          </Card>

          <Card>
            <CardHeader title="About this test" />
            <CardBody>
              <dl className="grid grid-cols-1 gap-4 text-sm sm:grid-cols-3">
                <div>
                  <dt className="text-xs text-slate-500">Test Case ID</dt>
                  <dd className="mt-1 font-mono font-semibold">
                    {testCase.structured_definition?.test_case_id ?? `#${testCase.id}`}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-slate-500">Priority / Severity</dt>
                  <dd className="mt-1">
                    {testCase.structured_definition?.priority ?? 'P2'} · {testCase.severity}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-slate-500">Last approval</dt>
                  <dd className="mt-1 text-slate-700">
                    {testCase.approved_at
                      ? `Approved by User #${testCase.approved_by ?? '—'} on ${formatDateTime(testCase.approved_at)}`
                      : testCase.rejection_reason
                        ? `Rejected: ${testCase.rejection_reason}`
                        : 'Not executed yet'}
                  </dd>
                </div>
              </dl>
            </CardBody>
          </Card>
        </div>
      )}
    </>
  );
}
