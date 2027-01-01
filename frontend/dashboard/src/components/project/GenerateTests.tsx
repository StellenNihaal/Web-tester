import { useEffect, useState } from 'react';
import { Sparkles } from 'lucide-react';
import type { CrawlBatch } from '../../api/crawlBatches';
import { enqueueBackendGenJob, enqueueFrontendGenJob } from '../../api/jobsApi';
import { jobStepText, useBackgroundJobs } from '../../context/BackgroundJobsContext';
import { groupByCategory, pageCategoryLabel } from '../testing/grouping';
import type { TestingModule } from '../testing/testingPaths';
import { Button, Card, CardBody, CardHeader, Checkbox, Input, JobProgress, Notice, useToast } from '../ui';

/** A page or an API endpoint that tests can be written for. */
export interface TestTarget {
  id: number;
  label: string;
  description?: string;
  /** Page category; endpoints have none. */
  category: string;
}

const TEXT = {
  frontend: {
    job: 'frontend_test_generation',
    targets: 'pages',
    focus: 'Focus on routes',
    none: 'There are no pages yet. Find them first, above.',
    placeholder: 'e.g. login validation, navigation links, P0 critical flows',
  },
  backend: {
    job: 'backend_test_generation',
    targets: 'endpoints',
    focus: 'Focus on endpoints',
    none: 'There are no endpoints yet. Add them first, above.',
    placeholder: 'e.g. auth checks, negative validation, P0 endpoints',
  },
} as const;

export interface GenerateTestsProps {
  module: TestingModule;
  projectId: number;
  targets: TestTarget[];
  /** The crawl the pages belong to. */
  batch?: CrawlBatch | null;
  /** Shows the tests that were written. */
  onTests: () => void;
}

/** The AI writes tests for the pages or endpoints found, or for the ticked ones only. */
export function GenerateTests({ module, projectId, targets, batch = null, onTests }: GenerateTestsProps) {
  const { showToast } = useToast();
  const { activeJobs, lastFinishedJob, trackJob, cancelJob } = useBackgroundJobs();
  const text = TEXT[module];
  const [count, setCount] = useState('10');
  const [focus, setFocus] = useState('');
  const [picked, setPicked] = useState<string[]>([]);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

  const job = activeJobs.find((j) => j.project_id === projectId && j.job_type === text.job) ?? null;
  // Only what is listed now: the pages of another crawl may have been ticked before.
  const ticked = targets.filter((t) => picked.includes(t.label)).map((t) => t.label);

  useEffect(() => {
    if (lastFinishedJob?.project_id !== projectId || lastFinishedJob.job_type !== text.job) return;
    if (lastFinishedJob.status === 'failed') {
      setError(lastFinishedJob.error_details || 'The tests could not be written.');
      return;
    }
    if (lastFinishedJob.status !== 'completed') return;
    const ref = lastFinishedJob.result_reference as { note?: string; auto_run?: { test_count?: number; error?: string } } | null;
    setNote(
      [
        'The new tests are written.',
        // Set when the AI did not answer for some pages: their tests only open the page.
        ref?.note && `${ref.note}.`,
        ref?.auto_run?.test_count && `${ref.auto_run.test_count} of them started by themselves.`,
        ref?.auto_run?.error && `They could not be started by themselves: ${ref.auto_run.error}`,
      ]
        .filter(Boolean)
        .join(' '),
    );
  }, [lastFinishedJob, projectId, text.job]);

  const start = async () => {
    setError(null);
    setNote(null);
    setStarting(true);
    try {
      // Every page ticked is the same as no choice.
      const only = ticked.length > 0 && ticked.length < targets.length ? `${text.focus}: ${ticked.join(', ')}` : '';
      const enqueue = module === 'frontend' ? enqueueFrontendGenJob : enqueueBackendGenJob;
      trackJob(
        await enqueue(projectId, {
          max_cases: Math.min(50, Math.max(1, Number(count) || 10)),
          focus: [only, focus.trim()].filter(Boolean).join(' | ') || undefined,
          ...(batch ? { crawl_batch_id: batch.id } : {}),
        }),
      );
      showToast({ title: 'The tests are being written', message: 'You can leave this page; they appear under Test Cases.', variant: 'info' });
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The tests could not be written.');
    } finally {
      setStarting(false);
    }
  };
  const tick = (labels: string[], on: boolean) => setPicked((prev) => [...prev.filter((l) => !labels.includes(l)), ...(on ? labels : [])]);

  return (
    <Card>
      <CardHeader
        title="Write new tests"
        description={
          ticked.length > 0
            ? `For the ${ticked.length} ticked ${text.targets}.`
            : `For all ${targets.length} ${text.targets}${batch ? ' of this crawl' : ''}, unless you tick some of them.`
        }
      />
      <CardBody className="space-y-4">
        {error && <Notice tone="error">{error}</Notice>}
        {note && !job && (
          <Notice>
            {note}{' '}
            <button type="button" className="font-medium text-blue-700 hover:underline" onClick={onTests}>
              See Test Cases
            </button>
          </Notice>
        )}
        <div className="grid grid-cols-1 items-end gap-4 @2xl:grid-cols-[9rem_minmax(0,1fr)_auto]">
          <Input label="How many (1–50)" type="number" min={1} max={50} value={count} onChange={(e) => setCount(e.target.value)} disabled={starting} />
          <Input label="What to focus on (optional)" placeholder={text.placeholder} value={focus} onChange={(e) => setFocus(e.target.value)} disabled={starting} />
          <Button loading={starting} disabled={targets.length === 0 || Boolean(job)} icon={<Sparkles className="h-4 w-4" />} onClick={() => void start()}>
            Write Tests
          </Button>
        </div>
        {job && (
          <JobProgress
            label="Writing new tests"
            percent={job.progress_percent}
            step={jobStepText(job, activeJobs)}
            onCancel={() => void cancelJob(job.id)}
          />
        )}
        {targets.length === 0 ? (
          <p className="text-xs text-amber-700">{batch ? 'The pages of this old crawl were not kept. Choose a newer crawl, or crawl again.' : text.none}</p>
        ) : (
          <div role="group" aria-label={`Only these ${text.targets}`}>
            <p className="mb-2 text-xs font-medium text-slate-700">Only these {text.targets} (optional)</p>
            <div className="max-h-72 space-y-4 overflow-y-auto rounded-lg border border-slate-200 bg-slate-50 p-3">
              {groupByCategory(targets, (t) => t.category).map((group) => {
                const labels = group.items.map((t) => t.label);
                const all = labels.every((l) => ticked.includes(l));
                return (
                  <div key={group.category}>
                    {module === 'frontend' && (
                      <label className="mb-1.5 flex items-center gap-2 text-xs font-semibold text-slate-800">
                        <input type="checkbox" checked={all} onChange={() => tick(labels, !all)} />
                        {pageCategoryLabel(group.category)} ({group.items.length})
                      </label>
                    )}
                    <div className="grid grid-cols-1 gap-2 @xl:grid-cols-2 @5xl:grid-cols-3">
                      {group.items.map((t) => (
                        <Checkbox key={t.id} label={t.label} description={t.description} checked={ticked.includes(t.label)} onChange={(e) => tick([t.label], e.target.checked)} />
                      ))}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </CardBody>
    </Card>
  );
}
