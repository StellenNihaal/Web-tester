import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Eye, Pencil, Play, Search, Sparkles } from 'lucide-react';
import { batchApproveTestCases } from '../api/approvals';
import { fetchAuthProfiles, type AuthProfileItem } from '../api/authProfiles';
import { listDiscoveredEndpoints } from '../api/backendDiscovery';
import { listCrawlBatches, type CrawlBatch } from '../api/crawlBatches';
import { listTestBatches, type TestBatch } from '../api/testBatches';
import { listDiscoveredPages } from '../api/frontendDiscovery';
import { updateTestCase } from '../api/testCases';
import { PlainSteps } from '../components/testing/PlainSteps';
import { Severity } from '../components/testing/Severity';
import {
  enqueueBackendGenJob,
  enqueueBackendRunJob,
  enqueueFrontendGenJob,
  enqueueFrontendRunJob,
} from '../api/jobsApi';
import { updateProject, type Project } from '../api/projects';
import { listProjectTestCases, type TestCaseRecord } from '../api/testGeneration';
import { jobStepText, useBackgroundJobs } from '../context/BackgroundJobsContext';
import { PageHeader } from '../components/layout/PageHeader';
import {
  groupByCategory,
  pageCategoryLabel,
  plainTitle,
  statusLabel,
  testStatus,
  testsInRuns,
} from '../components/testing/grouping';
import { BatchSelect, TestBatchSelect, TestCaseGroups } from '../components/testing/TestCaseGroups';
import { testingPath, type TestingModule } from '../components/testing/testingPaths';
import {
  Badge,
  Button,
  Checkbox,
  CollapsibleCard,
  DataTable,
  EmptyState,
  Input,
  JobProgress,
  LoadingState,
  Modal,
  Notice,
  Select,
  useToast,
  type TableColumn,
} from '../components/ui';

function testCode(tc: TestCaseRecord): string {
  return tc.structured_definition?.test_case_id ?? `#${tc.id}`;
}

function destructiveMeaning(tc: TestCaseRecord): string {
  return tc.is_destructive
    ? 'Destructive: it creates, changes or deletes data on the website.'
    : 'Not destructive: it only looks, filters, or tries something the website should refuse.';
}

/** A crawled page or API endpoint that tests can be written for. */
interface TestTarget {
  id: number;
  label: string;
  description?: string;
  /** Page category; endpoints have none. */
  category: string;
}

const MODULE_TEXT = {
  frontend: {
    name: 'Frontend',
    jobType: 'frontend_test_generation',
    runJobType: 'frontend_execution',
    targets: 'pages',
    pick: 'Only these pages (optional)',
    focusPrefix: 'Focus on routes',
    noTargets: 'No discovered pages yet. Run step 1, Login & Crawl, first.',
    placeholder: 'e.g. login validation, navigation links, P0 critical flows',
  },
  backend: {
    name: 'Backend',
    jobType: 'backend_test_generation',
    runJobType: 'backend_execution',
    targets: 'endpoints',
    pick: 'Only these endpoints (optional)',
    focusPrefix: 'Focus on endpoints',
    noTargets: 'No discovered API endpoints yet. Run step 1, Login & APIs, first.',
    placeholder: 'e.g. auth checks, negative validation, P0 endpoints',
  },
} as const;

async function loadTargets(module: TestingModule, projectId: number, crawlBatchId?: number): Promise<TestTarget[]> {
  if (module === 'frontend') {
    const pages = await listDiscoveredPages(projectId, crawlBatchId);
    return pages.map((p) => ({
      id: p.id,
      label: p.route_path,
      description: p.title ?? undefined,
      category: p.category ?? 'other',
    }));
  }
  const endpoints = await listDiscoveredEndpoints(projectId);
  return endpoints.map((ep) => ({
    id: ep.id,
    label: `${ep.method} ${ep.path}`,
    description: ep.summary ?? undefined,
    category: '',
  }));
}

export interface TestCasesPageProps {
  module: TestingModule;
  project: Project;
}

/** Step 2: generate the test cases of this module, and run the ticked ones as a background job. */
export function TestCasesPage({ module, project }: TestCasesPageProps) {
  const navigate = useNavigate();
  const { showToast } = useToast();
  const { activeJobs, lastFinishedJob, trackJob, cancelJob } = useBackgroundJobs();
  const projectId = project.id;
  const text = MODULE_TEXT[module];
  const [autoRun, setAutoRun] = useState(Boolean(project.auto_run_new_tests));
  const [savingAutoRun, setSavingAutoRun] = useState(false);
  useEffect(() => setAutoRun(Boolean(project.auto_run_new_tests)), [project.id, project.auto_run_new_tests]);

  /** Switching it on is the approval of the new tests that will run by themselves. */
  const changeAutoRun = async (on: boolean) => {
    setSavingAutoRun(true);
    try {
      const saved = await updateProject(projectId, { auto_run_new_tests: on });
      setAutoRun(Boolean(saved.auto_run_new_tests));
      showToast({
        title: on ? 'New tests will run by themselves' : 'New tests wait for your click',
        variant: 'success',
      });
    } catch (err) {
      showToast({
        title: 'Not changed',
        message: err instanceof Error ? err.message : 'The setting could not be saved.',
        variant: 'error',
      });
    } finally {
      setSavingAutoRun(false);
    }
  };

  const [targets, setTargets] = useState<TestTarget[]>([]);
  const [cases, setCases] = useState<TestCaseRecord[]>([]);
  const [batches, setBatches] = useState<CrawlBatch[]>([]);
  // null follows the newest crawl, also when another one finishes while this page is open.
  const [chosenBatchId, setChosenBatchId] = useState<number | null>(null);
  const [testBatches, setTestBatches] = useState<TestBatch[]>([]);
  // null follows the newest test batch, '' shows all of them.
  const [chosenTestBatch, setChosenTestBatch] = useState<string | null>(null);
  const latestLoad = useRef(0);
  const [selectedTargets, setSelectedTargets] = useState<string[]>([]);
  const [maxCases, setMaxCases] = useState('10');
  const [focus, setFocus] = useState('');

  // null: open by itself while there are no tests to show.
  const [generateOpen, setGenerateOpen] = useState<boolean | null>(null);

  const [loadingInit, setLoadingInit] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [inspectingCase, setInspectingCase] = useState<TestCaseRecord | null>(null);

  const [tickedIds, setTickedIds] = useState<number[]>([]);
  const [search, setSearch] = useState('');
  const [logins, setLogins] = useState<AuthProfileItem[]>([]);
  const [loginId, setLoginId] = useState('');
  const [screenSize, setScreenSize] = useState('1920x1080');
  const [executing, setExecuting] = useState(false);
  // Tests that change data on the website wait here until the user agrees.
  const [askingFor, setAskingFor] = useState<TestCaseRecord[] | null>(null);
  const [savingDestructive, setSavingDestructive] = useState(false);

  /** The user's own choice; the test keeps its status because what it does is unchanged. */
  const setDestructive = async (tc: TestCaseRecord, destructive: boolean) => {
    setSavingDestructive(true);
    try {
      const saved = (await updateTestCase(tc.id, { is_destructive: destructive })) as unknown as TestCaseRecord;
      setCases((all) => all.map((c) => (c.id === saved.id ? saved : c)));
      setInspectingCase(saved);
      showToast({ title: destructive ? 'Marked as destructive' : 'Marked as not destructive', variant: 'success' });
    } catch (err) {
      showToast({
        title: 'Not changed',
        message: err instanceof Error ? err.message : 'Could not change it.',
        variant: 'error',
      });
    } finally {
      setSavingDestructive(false);
    }
  };

  const loadData = useCallback(async () => {
    const load = ++latestLoad.current;
    try {
      const batchList = await listCrawlBatches(module, projectId);
      const [targetList, caseList, testBatchList] = await Promise.all([
        loadTargets(module, projectId, chosenBatchId ?? batchList[0]?.id),
        listProjectTestCases(projectId, module),
        listTestBatches(module, projectId),
      ]);
      if (load !== latestLoad.current) return; // another batch was chosen meanwhile
      setBatches(batchList);
      setTargets(targetList);
      setCases(caseList);
      setTestBatches(testBatchList);
      setSelectedTargets([]);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load project test data.');
    } finally {
      setLoadingInit(false);
    }
  }, [module, projectId, chosenBatchId]);

  const batch = batches.find((b) => b.id === chosenBatchId) ?? batches[0] ?? null;
  const crawlCases = batch ? cases.filter((tc) => tc.crawl_batch_id === batch.id) : cases;
  // The batch the AI is writing now is shown at once, and fills up part by part (its id is the job's id).
  const writingJob =
    activeJobs.find(
      (j) =>
        j.project_id === projectId && j.job_type === text.jobType && (j.status === 'running' || j.status === 'queued'),
    ) ?? null;
  const writingBatch: TestBatch | null =
    writingJob && !testBatches.some((b) => b.id === writingJob.id)
      ? {
          id: writingJob.id,
          number: Math.max(0, ...testBatches.map((b) => b.number)) + 1,
          crawl_batch_id: batch?.id ?? null,
          test_case_count: 0,
          created_at: writingJob.created_at,
        }
      : null;
  const allTestBatches = writingBatch ? [writingBatch, ...testBatches] : testBatches;
  const ownTestBatches = batch
    ? allTestBatches.filter((b) => b.crawl_batch_id === batch.id || b.id === writingJob?.id)
    : allTestBatches;
  const testBatchId = chosenTestBatch ?? String(writingJob?.id ?? ownTestBatches[0]?.id ?? '');
  const showsWritingBatch = writingJob !== null && testBatchId === String(writingJob.id);
  const batchCases = testBatchId
    ? crawlCases.filter((tc) => String(tc.generation_job_id) === testBatchId)
    : // "All" also shows tests that belong to no crawl; they are offered nowhere else.
      cases.filter((tc) => crawlCases.includes(tc) || tc.crawl_batch_id == null);
  const wanted = search.trim().toLowerCase();
  const shownCases = batchCases.filter((tc) =>
    [tc.title, tc.target_identifier, testCode(tc)].some((s) => s.toLowerCase().includes(wanted)),
  );
  // Tests a run already holds show as running and cannot be started again until it ends.
  const inRuns = testsInRuns(activeJobs, projectId);
  const canStart = (tc: TestCaseRecord) => tc.approval_status !== 'rejected' && !inRuns.has(tc.id);
  const runnable = shownCases.filter(canStart);
  // Only what is on the screen: a hidden test must not run by accident.
  const ticked = runnable.filter((tc) => tickedIds.includes(tc.id));
  const allTicked = runnable.length > 0 && ticked.length === runnable.length;

  useEffect(() => {
    void loadData();
  }, [loadData]);

  // While the AI writes, its tests appear part by part. Only the tests are read again: what is typed stays.
  const writingJobId = writingJob?.id ?? null;
  useEffect(() => {
    if (writingJobId === null) return;
    const timer = window.setInterval(() => {
      void Promise.all([listProjectTestCases(projectId, module), listTestBatches(module, projectId)])
        .then(([caseList, testBatchList]) => {
          setCases(caseList);
          setTestBatches(testBatchList);
        })
        .catch(() => {
          // The next look, or the end of the job, brings them.
        });
    }, 5000);
    return () => window.clearInterval(timer);
  }, [writingJobId, projectId, module]);

  useEffect(() => {
    fetchAuthProfiles(projectId)
      .then((all) => setLogins(all.filter((p) => p.module_type === module && p.is_active)))
      .catch(() => setLogins([]));
  }, [module, projectId]);

  const runningJob = activeJobs.find((j) => j.project_id === projectId && j.job_type === text.runJobType) ?? null;
  const activeJob = activeJobs.find((j) => j.project_id === projectId && j.job_type === text.jobType) ?? null;

  useEffect(() => {
    if (lastFinishedJob?.project_id !== projectId) return;
    if (module === 'frontend' && lastFinishedJob.job_type === 'website_crawl') void loadData();
    if (lastFinishedJob.job_type === text.jobType) {
      if (lastFinishedJob.status === 'failed' && lastFinishedJob.error_details) {
        setError(lastFinishedJob.error_details);
      }
      // Set when the AI did not answer for some pages: their tests only open the page.
      const ref = lastFinishedJob.result_reference as
        { note?: string; auto_run?: { test_count?: number; error?: string } } | null | undefined;
      if (ref?.note) setError(`${ref.note}.`);
      if (ref?.auto_run?.test_count) {
        showToast({
          title: `${ref.auto_run.test_count} test(s) started by themselves`,
          message: 'The most critical ones and the ones that change data. Their results appear in step 3, Execution.',
          variant: 'info',
        });
      } else if (ref?.auto_run?.error) {
        setError(`The new tests could not be started by themselves: ${ref.auto_run.error}`);
      }
      void loadData();
    }
  }, [lastFinishedJob, projectId, module, text.jobType, loadData]);

  const handleGenerate = async () => {
    setError(null);
    setGenerating(true);
    try {
      const focusParts: string[] = [];
      // Every page ticked is the same as no choice.
      if (selectedTargets.length > 0 && targets.some((t) => !selectedTargets.includes(t.label))) {
        focusParts.push(`${text.focusPrefix}: ${selectedTargets.join(', ')}`);
      }
      if (focus.trim()) focusParts.push(focus.trim());

      const enqueue = module === 'frontend' ? enqueueFrontendGenJob : enqueueBackendGenJob;
      const job = await enqueue(projectId, {
        max_cases: Math.min(50, Math.max(1, Number(maxCases) || 10)),
        focus: focusParts.join(' | ') || undefined,
        ...(batch ? { crawl_batch_id: batch.id } : {}),
      });
      setGenerateOpen(false);
      setChosenTestBatch(String(job.id)); // the new batch, which fills up while the AI writes
      trackJob(job);
      showToast({
        title: `${text.name} AI Job #${job.id} queued`,
        message: 'Generation runs in the background — you can navigate away safely.',
        variant: 'info',
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : `${text.name} generation failed.`;
      setError(msg);
      showToast({ title: 'Generation failed', message: msg, variant: 'error' });
    } finally {
      setGenerating(false);
    }
  };

  const execute = async (tests: TestCaseRecord[], confirmed: boolean) => {
    setAskingFor(null);
    setError(null);
    setExecuting(true);
    try {
      // The click is the approval, for exactly these tests. The server refuses to run any other.
      const unapproved = tests.filter((tc) => tc.approval_status !== 'approved').map((tc) => tc.id);
      if (unapproved.length > 0) await batchApproveTestCases(projectId, unapproved, confirmed);
      const payload = {
        test_case_ids: tests.map((tc) => tc.id),
        auth_profile_id: loginId ? Number(loginId) : null,
        confirm_destructive: confirmed,
      };
      const [width, height] = screenSize.split('x').map(Number);
      const job =
        module === 'frontend'
          ? await enqueueFrontendRunJob(projectId, {
              ...payload,
              browser: 'chromium',
              viewport_width: width,
              viewport_height: height,
            })
          : await enqueueBackendRunJob(projectId, payload);
      trackJob(job);
      setTickedIds([]);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'The tests could not be started.';
      setError(msg);
      showToast({ title: 'Tests not started', message: msg, variant: 'error' });
    } finally {
      setExecuting(false);
      void loadData();
    }
  };

  const requestExecute = (tests: TestCaseRecord[]) => {
    const changing = tests.filter((tc) => tc.is_destructive);
    if (changing.length === 0) {
      void execute(tests, false);
    } else if (project.environment_type === 'production') {
      setError(
        `Not started: ${changing.map(testCode).join(', ')} would change data, and this project is set to production. Untick them.`,
      );
    } else {
      setAskingFor(tests);
    }
  };

  const toggleTicked = (tests: TestCaseRecord[], on: boolean) => {
    const ids = tests.map((tc) => tc.id);
    setTickedIds((prev) => [...prev.filter((id) => !ids.includes(id)), ...(on ? ids : [])]);
  };

  const columnsFor = (items: TestCaseRecord[], label: string): TableColumn<TestCaseRecord>[] => {
    const own = items.filter(canStart);
    const ownTicked = own.length > 0 && own.every((tc) => tickedIds.includes(tc.id));
    return [
      {
        key: 'select',
        header: (
          <input
            type="checkbox"
            aria-label={`Select all ${label} tests`}
            checked={ownTicked}
            disabled={own.length === 0}
            onChange={() => toggleTicked(own, !ownTicked)}
          />
        ),
        render: (tc) => (
          <input
            type="checkbox"
            aria-label={`Select ${tc.title}`}
            checked={canStart(tc) && tickedIds.includes(tc.id)}
            disabled={!canStart(tc)}
            title={inRuns.has(tc.id) ? 'Already running' : undefined}
            onChange={(e) => toggleTicked([tc], e.target.checked)}
          />
        ),
      },
      {
        key: 'title',
        header: (
          <span className="text-sm text-slate-800">
            {label} <span className="font-normal text-slate-500">({items.length})</span>
          </span>
        ),
        className: 'w-full min-w-64 whitespace-normal',
        render: (tc) => (
          <div>
            <div className="font-medium text-slate-900">{plainTitle(tc.title)}</div>
            <div className="mt-0.5 flex flex-wrap items-center gap-x-2 text-xs text-slate-500">
              <span className="font-mono font-semibold text-slate-600">{testCode(tc)}</span>
              <span className="break-all">{tc.target_identifier}</span>
              {!tc.created_by_ai && <Badge tone="neutral">Basic check, not from AI</Badge>}
            </div>
          </div>
        ),
      },
      {
        key: 'priority',
        header: 'Priority',
        render: (tc) => (
          <span className="text-xs font-medium text-slate-600">{tc.structured_definition?.priority ?? 'P2'}</span>
        ),
      },
      {
        key: 'severity',
        header: 'Severity',
        className: 'min-w-28',
        render: (tc) => <Severity level={tc.severity} />,
      },
      {
        key: 'destructive',
        header: 'Destructive',
        render: (tc) => (
          <span title={destructiveMeaning(tc)}>
            {tc.is_destructive ? <Badge tone="red">Yes</Badge> : <span className="text-xs text-slate-500">No</span>}
          </span>
        ),
      },
      {
        key: 'status',
        header: 'Status',
        className: 'min-w-24',
        render: (tc) =>
          inRuns.has(tc.id) ? (
            <Badge tone="blue">
              <span className="mr-1.5 inline-block h-1.5 w-1.5 animate-pulse rounded-full bg-blue-600" aria-hidden />
              {inRuns.get(tc.id) === 'running' ? 'Running' : 'Waiting to run'}
            </Badge>
          ) : (
            <Badge tone={testStatus(tc.approval_status).tone}>{testStatus(tc.approval_status).label}</Badge>
          ),
      },
      {
        key: 'actions',
        header: '',
        className: 'text-right',
        render: (tc) => (
          <div className="inline-flex items-center justify-end gap-1">
            <Button
              variant="ghost"
              size="sm"
              icon={<Eye className="h-3.5 w-3.5" />}
              onClick={() => setInspectingCase(tc)}
            >
              Inspect
            </Button>
            <Button
              variant="ghost"
              size="sm"
              icon={<Play className="h-3.5 w-3.5" />}
              aria-label={`Execute ${testCode(tc)}`}
              disabled={executing || !canStart(tc)}
              title={inRuns.has(tc.id) ? 'Already running' : undefined}
              onClick={() => requestExecute([tc])}
            >
              Execute
            </Button>
          </div>
        ),
      },
    ];
  };

  if (loadingInit) {
    return <LoadingState title="Loading AI Test Case Generation" />;
  }

  const showGenerate = generateOpen ?? cases.length === 0;

  const testBatchList = (
    <div>
      <p className="mb-1.5 text-xs font-medium text-slate-700">Tests from</p>
      <TestBatchSelect
        testBatches={ownTestBatches}
        value={testBatchId}
        onChange={setChosenTestBatch}
        writingId={writingJob?.id ?? null}
      />
    </div>
  );

  return (
    <>
      <PageHeader
        section
        title="Test Cases"
        description="Tick the tests you want and click Execute. Nothing runs before that."
      />

      <div className="space-y-5">
        {error && <Notice tone="error">{error}</Notice>}

        {activeJob && (
          <JobProgress
            label={`Writing new tests, job #${activeJob.id} (${activeJob.status})`}
            percent={activeJob.progress_percent}
            step={jobStepText(activeJob, activeJobs)}
            onCancel={() => void cancelJob(activeJob.id)}
          />
        )}

        {runningJob && (
          <JobProgress
            label={`Test job #${runningJob.id} (${runningJob.status})`}
            percent={runningJob.progress_percent}
            step={jobStepText(runningJob, activeJobs)}
            onCancel={() => void cancelJob(runningJob.id)}
            action={
              <Button
                variant="secondary"
                size="sm"
                onClick={() => navigate(testingPath(module, 'execution', { projectId }))}
              >
                Open Execution
              </Button>
            }
          />
        )}

        {batch && (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <p className="mb-1.5 text-xs font-medium text-slate-700">Pages from</p>
              <BatchSelect
                batches={batches}
                value={String(batch.id)}
                onChange={(value) => {
                  setChosenBatchId(Number(value));
                  setChosenTestBatch(null);
                }}
              />
            </div>
            {ownTestBatches.length > 0 && testBatchList}
          </div>
        )}
        {!batch && ownTestBatches.length > 0 && <div className="max-w-md">{testBatchList}</div>}

        <CollapsibleCard
          title="Generate new tests"
          icon={<Sparkles className="h-4 w-4" />}
          summary={
            targets.length > 0
              ? `The AI writes tests for ${batch ? 'the' : 'all'} ${targets.length} ${text.targets}${batch ? ' of this crawl' : ''}. They become a test batch of their own.`
              : undefined
          }
          open={showGenerate}
          onToggle={setGenerateOpen}
        >
          <div className="space-y-4">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-4 items-end">
              <Input
                label="How many tests (1–50)"
                type="number"
                min={1}
                max={50}
                value={maxCases}
                onChange={(e) => setMaxCases(e.target.value)}
                disabled={generating}
              />
              <div className="sm:col-span-2">
                <Input
                  label="What to focus on (optional)"
                  placeholder={text.placeholder}
                  value={focus}
                  onChange={(e) => setFocus(e.target.value)}
                  disabled={generating}
                />
              </div>
              <Button
                variant="primary"
                loading={generating || Boolean(activeJob)}
                disabled={targets.length === 0 || Boolean(activeJob)}
                icon={<Sparkles className="h-4 w-4" />}
                onClick={() => void handleGenerate()}
              >
                {activeJob
                  ? `Generating (${activeJob.progress_percent}%)...`
                  : generating
                    ? 'Queueing...'
                    : `Generate ${text.name} Tests`}
              </Button>
            </div>

            <label className="flex items-start gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2">
              <input
                type="checkbox"
                className="mt-0.5"
                checked={autoRun}
                disabled={savingAutoRun}
                onChange={(e) => void changeAutoRun(e.target.checked)}
              />
              <span>
                <span className="block text-sm font-medium text-slate-900">Run new tests by themselves</span>
                <span className="block text-xs text-slate-600">
                  When tests are written, the critical and high ones and the ones that change data run at once (up to
                  20, most critical first). Medium and low tests wait for your Execute click. Tests that change data
                  never run on a production project.
                </span>
              </span>
            </label>

            {targets.length > 0 ? (
              <div>
                <p className="mb-2 text-xs font-medium text-slate-700">{text.pick}</p>
                <div className="max-h-72 space-y-4 overflow-y-auto rounded-lg border border-slate-200 bg-slate-50 p-3">
                  {groupByCategory(targets, (t) => t.category).map((group) => {
                    const labels = group.items.map((t) => t.label);
                    const allTicked = labels.every((label) => selectedTargets.includes(label));
                    return (
                      <div key={group.category}>
                        {module === 'frontend' && (
                          <label className="mb-1.5 flex items-center gap-2 text-xs font-semibold text-slate-800">
                            <input
                              type="checkbox"
                              checked={allTicked}
                              onChange={() =>
                                setSelectedTargets((prev) => [
                                  ...prev.filter((label) => !labels.includes(label)),
                                  ...(allTicked ? [] : labels),
                                ])
                              }
                            />
                            {pageCategoryLabel(group.category)} ({group.items.length})
                          </label>
                        )}
                        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
                          {group.items.map((target) => (
                            <Checkbox
                              key={target.id}
                              label={target.label}
                              description={target.description}
                              checked={selectedTargets.includes(target.label)}
                              onChange={(e) =>
                                setSelectedTargets((prev) =>
                                  e.target.checked
                                    ? [...prev, target.label]
                                    : prev.filter((label) => label !== target.label),
                                )
                              }
                            />
                          ))}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            ) : (
              <p className="text-xs text-amber-700">
                {batch
                  ? 'The pages of this old crawl were not kept. Choose a newer crawl, or crawl again.'
                  : text.noTargets}
              </p>
            )}
          </div>
        </CollapsibleCard>

        {batchCases.length > 0 && (
          <div className="z-10 flex flex-wrap items-center gap-2 rounded-xl border border-slate-200 bg-white/95 p-2.5 shadow-md shadow-slate-200/60 backdrop-blur-sm sm:sticky sm:top-14 sm:-mx-1">
            <div className="relative min-w-48 flex-1">
              <Input
                aria-label="Search test cases"
                placeholder="Search ID, title, or page..."
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                className="pl-9"
              />
              <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
            </div>
            {logins.length > 0 && (
              <div className="w-full sm:w-52">
                <Select
                  aria-label="Login for the tests"
                  value={loginId}
                  onChange={(e) => setLoginId(e.target.value)}
                  options={[
                    // Browser tests that need a login use the project's own one by themselves.
                    { value: '', label: module === 'frontend' ? 'Login: automatic' : 'Without login' },
                    ...logins.map((p) => ({ value: String(p.id), label: `Login: ${p.name}` })),
                  ]}
                />
              </div>
            )}
            {module === 'frontend' && (
              <div className="w-full sm:w-40">
                <Select
                  aria-label="Screen size"
                  value={screenSize}
                  onChange={(e) => setScreenSize(e.target.value)}
                  options={[
                    { value: '1920x1080', label: 'Desktop, large' },
                    { value: '1280x720', label: 'Desktop, small' },
                    { value: '768x1024', label: 'Tablet' },
                    { value: '375x812', label: 'Phone' },
                  ]}
                />
              </div>
            )}
            <Button
              variant="secondary"
              disabled={runnable.length === 0}
              onClick={() => toggleTicked(runnable, !allTicked)}
            >
              {allTicked ? 'Deselect All' : 'Select All'}
            </Button>
            <Button
              variant="primary"
              loading={executing}
              disabled={ticked.length === 0}
              icon={<Play className="h-4 w-4" />}
              onClick={() => requestExecute(ticked)}
            >
              {`Execute (${ticked.length})`}
            </Button>
          </div>
        )}

        {showsWritingBatch && batchCases.length > 0 && (
          <Notice tone="info" className="mb-4">
            {`${batchCases.length} test(s) written so far. More are coming: ${writingJob?.current_step ?? 'the AI is writing'}.`}
          </Notice>
        )}

        {showsWritingBatch && batchCases.length === 0 ? (
          <EmptyState
            title="The AI is writing the tests of this batch"
            description={`They appear here as soon as the first part is written, usually within 1–2 minutes. ${writingJob ? jobStepText(writingJob, activeJobs) : ''}`}
          />
        ) : batchCases.length > 0 && shownCases.length === 0 ? (
          <EmptyState title="No test matches your search" description="Clear the search field." />
        ) : shownCases.length === 0 ? (
          <EmptyState
            title={`No ${module} test cases generated yet`}
            description={`Click Generate ${text.name} Tests.`}
          />
        ) : (
          <TestCaseGroups
            module={module}
            cases={shownCases}
            batches={batches}
            testBatches={testBatches}
            renderCases={(items, label) => (
              <DataTable columns={columnsFor(items, label)} data={items} rowKey={(tc) => tc.id} />
            )}
          />
        )}
      </div>

      <Modal
        open={Boolean(inspectingCase)}
        onClose={() => setInspectingCase(null)}
        title={inspectingCase ? plainTitle(inspectingCase.title) : 'Test Case Details'}
        description={inspectingCase?.description}
        maxWidthClass="max-w-2xl"
      >
        {inspectingCase && (
          <div className="space-y-4 text-xs">
            <div className="flex flex-wrap gap-2">
              <Badge tone="neutral">{testCode(inspectingCase)}</Badge>
              <Badge tone={inspectingCase.module_type === 'frontend' ? 'blue' : 'neutral'}>
                {inspectingCase.module_type} · {inspectingCase.category}
              </Badge>
              <Badge tone="blue">Priority: {inspectingCase.structured_definition?.priority ?? 'P2'}</Badge>
              <Badge tone="neutral">Severity: {statusLabel(inspectingCase.severity)}</Badge>
              <Badge tone={testStatus(inspectingCase.approval_status).tone}>
                {testStatus(inspectingCase.approval_status).label}
              </Badge>
            </div>

            <div
              className={`flex flex-wrap items-start justify-between gap-3 rounded-lg border px-3 py-2 ${
                inspectingCase.is_destructive ? 'border-red-200 bg-red-50' : 'border-emerald-200 bg-emerald-50'
              }`}
            >
              <div className="min-w-0 flex-1">
                <p className={inspectingCase.is_destructive ? 'text-red-700' : 'text-emerald-700'}>
                  {destructiveMeaning(inspectingCase)}
                </p>
                {inspectingCase.structured_definition?.destructive_reason && (
                  <p className="mt-0.5 text-xs text-slate-600">
                    {inspectingCase.structured_definition.destructive_reason}
                  </p>
                )}
              </div>
              <Button
                variant="secondary"
                size="sm"
                loading={savingDestructive}
                onClick={() => void setDestructive(inspectingCase, !inspectingCase.is_destructive)}
              >
                {inspectingCase.is_destructive ? 'Mark as not destructive' : 'Mark as destructive'}
              </Button>
            </div>

            <div>
              <h4 className="font-semibold text-slate-900">Needed before the test</h4>
              {(inspectingCase.structured_definition?.preconditions ?? []).length === 0 ? (
                <p className="mt-0.5 text-slate-500">Nothing.</p>
              ) : (
                <ul className="mt-1 list-disc pl-4 text-slate-700">
                  {(inspectingCase.structured_definition?.preconditions ?? []).map((pre, i) => (
                    <li key={i}>{pre}</li>
                  ))}
                </ul>
              )}
            </div>

            <div>
              <h4 className="font-semibold text-slate-900 mb-1">What this test does</h4>
              <PlainSteps testCase={inspectingCase} />
            </div>

            <div>
              <h4 className="font-semibold text-slate-900">What should happen</h4>
              <p className="mt-0.5 text-slate-700">{inspectingCase.expected_result}</p>
            </div>

            <div className="flex items-center justify-end gap-2 border-t border-slate-100 pt-3">
              <Button variant="secondary" size="sm" onClick={() => setInspectingCase(null)}>
                Close
              </Button>
              <Button
                variant="secondary"
                size="sm"
                icon={<Pencil className="h-3.5 w-3.5" />}
                onClick={() => navigate(testingPath(module, 'test-cases', { projectId, id: inspectingCase.id }))}
              >
                Edit or reject
              </Button>
            </div>
          </div>
        )}
      </Modal>

      <Modal
        open={Boolean(askingFor)}
        onClose={() => setAskingFor(null)}
        title="Some tests are destructive"
        description={`${askingFor?.filter((tc) => tc.is_destructive).length ?? 0} of ${askingFor?.length ?? 0} test(s) create, save or delete something on ${project.base_url}.`}
        footer={
          <>
            <Button variant="secondary" onClick={() => setAskingFor(null)}>
              Cancel
            </Button>
            <Button variant="primary" onClick={() => askingFor && void execute(askingFor, true)}>
              {`Yes, execute ${askingFor?.length ?? 0} test(s)`}
            </Button>
          </>
        }
      >
        <ul className="max-h-64 list-disc space-y-1 overflow-y-auto pl-5 text-sm text-slate-700">
          {askingFor
            ?.filter((tc) => tc.is_destructive)
            .map((tc) => (
              <li key={tc.id}>{tc.title.includes(testCode(tc)) ? tc.title : `${testCode(tc)} — ${tc.title}`}</li>
            ))}
        </ul>
      </Modal>
    </>
  );
}
