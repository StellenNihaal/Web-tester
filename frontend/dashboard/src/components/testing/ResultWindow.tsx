import { useEffect, useState } from 'react';
import { Download, RotateCw } from 'lucide-react';
import { batchApproveTestCases, getTestCaseById } from '../../api/approvals';
import { enqueueBackendRunJob, enqueueFrontendRunJob } from '../../api/jobsApi';
import { useBackgroundJobs } from '../../context/BackgroundJobsContext';
import type { EvidenceArtifactRecord, TestResultRecord, TestRunRecord } from '../../api/executions';
import { fetchAuthorizedBlob } from '../../api/reportsApi';
import type { TestCaseRecord } from '../../api/testGeneration';
import { Badge, Button, Modal } from '../ui';
import { FailureText } from './FailureText';
import { plainTitle, resultLabel, resultTone, testsInRuns } from './grouping';
import { PlainSteps } from './PlainSteps';
import { describeStep } from './describeTest';

interface Picture {
  id: number;
  label: string;
  url: string;
}

const GOAL = {
  yes: { label: 'Yes', tone: 'green' },
  no: { label: 'No', tone: 'red' },
  unsure: { label: 'Not certain', tone: 'neutral' },
} as const;

const fileName = (artifact: EvidenceArtifactRecord) =>
  artifact.file_path.split(/[\\/]/).pop() ?? `evidence_${artifact.id}`;

function whyNoVideo(result: TestResultRecord): string {
  const protection = result.response_snapshot?.evidence_protection as { video_recording_enabled?: boolean } | undefined;
  return protection?.video_recording_enabled === false
    ? 'No video: recording was switched off for signed-in tests when this test ran. Run it again to get one.'
    : 'No video: the test stopped before the browser could record anything.';
}

async function download(artifact: EvidenceArtifactRecord) {
  const url = URL.createObjectURL(await fetchAuthorizedBlob(`/api/v1/evidence/${artifact.id}`));
  const a = document.createElement('a');
  a.href = url;
  a.download = fileName(artifact);
  a.click();
  URL.revokeObjectURL(url);
}

export interface ResultWindowProps {
  run: TestRunRecord;
  result: TestResultRecord;
  onClose: () => void;
  /** Called once the test is queued again, so the page can show its new result. */
  onRunAgain?: (jobId: number) => void;
}

/** One test of a run, on top of the page: its result, its video, what it does, and its pictures. */
export function ResultWindow({ run, result, onClose, onRunAgain }: ResultWindowProps) {
  const { activeJobs, trackJob } = useBackgroundJobs();
  // The test is already in a run that has not ended: starting it again would run it twice.
  const alreadyRunning = testsInRuns(activeJobs ?? [], run.project_id).has(result.test_case_id);
  const [confirming, setConfirming] = useState(false);
  const [starting, setStarting] = useState(false);
  const [startError, setStartError] = useState<string | null>(null);
  const [testCase, setTestCase] = useState<TestCaseRecord | null>(null);
  const [testMissing, setTestMissing] = useState(false);
  const [videoUrl, setVideoUrl] = useState<string | null>(null);
  const [videoFailed, setVideoFailed] = useState(false);
  const [pictures, setPictures] = useState<Picture[]>([]);

  const video = result.artifacts.find((a) => a.artifact_type === 'video');
  const trace = result.artifacts.find((a) => a.artifact_type === 'trace');

  // The window is opened anew for each result, and a finished result does not change.
  useEffect(() => {
    let closed = false;
    const urls: string[] = [];
    const load = async (artifact: EvidenceArtifactRecord): Promise<string | null> => {
      const blob = await fetchAuthorizedBlob(`/api/v1/evidence/${artifact.id}`);
      if (closed) return null;
      urls.push(URL.createObjectURL(blob));
      return urls[urls.length - 1];
    };

    getTestCaseById(result.test_case_id)
      .then((tc) => !closed && setTestCase(tc))
      .catch(() => !closed && setTestMissing(true));
    const loadEvidence = async () => {
      if (video) {
        try {
          setVideoUrl(await load(video));
        } catch {
          if (!closed) setVideoFailed(true);
        }
      }
      for (const shot of result.artifacts.filter((a) => a.artifact_type === 'screenshot')) {
        if (closed) return;
        try {
          const url = await load(shot);
          if (url) setPictures((prev) => [...prev, { id: shot.id, label: fileName(shot), url }]);
        } catch {
          // One missing picture must not hide the others.
        }
      }
    };
    void loadEvidence();
    return () => {
      closed = true;
      urls.forEach((url) => URL.revokeObjectURL(url));
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [result.id]);

  /** Runs this one test again with the same login, browser and screen as this result. The click is the approval. */
  const runAgain = async (confirmed: boolean) => {
    if (!testCase) return;
    if (testCase.is_destructive && !confirmed) {
      setConfirming(true);
      return;
    }
    setConfirming(false);
    setStartError(null);
    setStarting(true);
    try {
      if (testCase.approval_status !== 'approved') {
        await batchApproveTestCases(run.project_id, [testCase.id], confirmed);
      }
      const payload = {
        test_case_ids: [testCase.id],
        auth_profile_id: run.auth_profile_id,
        confirm_destructive: confirmed,
      };
      const job =
        testCase.module_type === 'frontend'
          ? await enqueueFrontendRunJob(run.project_id, {
              ...payload,
              browser: 'chromium',
              viewport_width: run.viewport_width ?? 1920,
              viewport_height: run.viewport_height ?? 1080,
            })
          : await enqueueBackendRunJob(run.project_id, payload);
      trackJob(job);
      onRunAgain?.(job.id);
      onClose();
    } catch (err) {
      setStartError(err instanceof Error ? err.message : 'The test could not be started.');
    } finally {
      setStarting(false);
    }
  };

  // The picture taken when the test went wrong has the place marked in red (see frontend_executor._mark_problem).
  const wentWrong = result.status !== 'passed';
  const problemPicture = wentWrong ? (pictures.find((p) => p.label.endsWith('_final.png')) ?? null) : null;
  const firstBad = (result.step_outcomes ?? []).findIndex((o) => o === 'failed' || o === 'error');
  const problemStep = firstBad >= 0 ? firstBad : null;
  const steps = (testCase?.structured_definition?.steps ?? []) as Array<Record<string, unknown>>;

  return (
    <Modal
      open
      onClose={onClose}
      title={result.test_title ? plainTitle(result.test_title) : `Test #${result.test_case_id}`}
      description={`Screen ${run.viewport_width ?? 1920}×${run.viewport_height ?? 1080} · took ${((result.duration_ms ?? result.response_time_ms ?? 0) / 1000).toFixed(1)} s`}
      maxWidthClass="max-w-6xl"
      footer={
        <>
          {trace && (
            <Button
              variant="secondary"
              size="sm"
              icon={<Download className="h-3.5 w-3.5" />}
              onClick={() => void download(trace)}
            >
              Download Trace
            </Button>
          )}
          {video && (
            <Button
              variant="secondary"
              size="sm"
              icon={<Download className="h-3.5 w-3.5" />}
              onClick={() => void download(video)}
            >
              Download Video
            </Button>
          )}
          {confirming ? (
            <>
              <span className="text-xs font-medium text-red-700">This test changes data on the website.</span>
              <Button variant="secondary" size="sm" onClick={() => setConfirming(false)}>
                Cancel
              </Button>
              <Button variant="danger" size="sm" loading={starting} onClick={() => void runAgain(true)}>
                Yes, run it again
              </Button>
            </>
          ) : (
            <Button
              variant="secondary"
              size="sm"
              icon={<RotateCw className="h-3.5 w-3.5" />}
              loading={starting}
              disabled={!testCase || alreadyRunning}
              title={
                testMissing ? 'This test no longer exists.' : alreadyRunning ? 'This test is running now.' : undefined
              }
              onClick={() => void runAgain(false)}
            >
              {alreadyRunning ? 'Running…' : 'Run again'}
            </Button>
          )}
          <Button variant="primary" size="sm" onClick={onClose}>
            Close
          </Button>
        </>
      }
    >
      <div className="space-y-5">
        {startError && (
          <p role="alert" className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
            Not started: {startError}
          </p>
        )}
        <section aria-label="Result" className="flex items-start gap-3">
          <Badge tone={resultTone(result.status, result.with_warnings)}>
            {resultLabel(result.status, result.with_warnings)}
          </Badge>
          <div className="min-w-0 flex-1">
            {result.explanation || result.error_description ? (
              <FailureText explanation={result.explanation} details={result.error_description} />
            ) : (
              <span className="text-slate-900">
                {result.actual_result?.replace('All assertions passed', 'All checks passed') ?? '—'}
              </span>
            )}
          </div>
        </section>

        {problemPicture && (
          <section aria-label="Where it went wrong" className="rounded-lg border border-red-200 bg-red-50 p-3">
            <h3 className="font-semibold text-red-800">Where it went wrong</h3>
            <p className="mt-0.5 text-sm text-red-800">
              {problemStep !== null ? `Step ${problemStep + 1}: ${describeStep(steps[problemStep] ?? {})}. ` : ''}
              The red box on the picture shows the place on the page.
            </p>
            <a href={problemPicture.url} target="_blank" rel="noreferrer" className="mt-2 block">
              <img
                src={problemPicture.url}
                alt="The page where the test went wrong, with the place marked in red"
                className="max-h-[32rem] w-full rounded-md border border-red-200 bg-white object-contain object-top"
              />
            </a>
          </section>
        )}

        {result.review && (
          <section aria-label="Goal check" className="rounded-lg border border-slate-200 bg-slate-50 px-4 py-3">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="font-semibold text-slate-900">Is this what the test was looking for?</h3>
              <Badge tone={GOAL[result.review.goal_reached].tone}>{GOAL[result.review.goal_reached].label}</Badge>
            </div>
            <p className="mt-1 text-slate-700">{result.review.reason}</p>
            {result.review.evidence && (
              <p className="mt-1 text-xs text-slate-500">The website said: “{result.review.evidence}”</p>
            )}
            <p className="mt-1 text-xs text-slate-500">
              This is the opinion of the AI. The video shows what really happened.
            </p>
          </section>
        )}

        <div className={run.module_type === 'frontend' ? 'grid grid-cols-1 gap-5 lg:grid-cols-5' : ''}>
          {run.module_type === 'frontend' && (
            <section aria-label="Video" className="lg:col-span-3">
              <h3 className="mb-1.5 font-semibold text-slate-900">Video</h3>
              {videoUrl ? (
                <video
                  src={videoUrl}
                  controls
                  autoPlay
                  muted
                  className="w-full rounded-lg border border-slate-200 bg-black"
                />
              ) : (
                <p className="text-slate-600">
                  {!video
                    ? whyNoVideo(result)
                    : videoFailed
                      ? 'The video could not be loaded.'
                      : 'Loading the video...'}
                </p>
              )}
            </section>
          )}

          <section aria-label="Test case details" className="space-y-3 lg:col-span-2">
            {testCase ? (
              <>
                <div>
                  <h3 className="font-semibold text-slate-900">What should happen</h3>
                  <p className="mt-0.5">{testCase.expected_result}</p>
                </div>
                <div>
                  <h3 className="mb-1.5 font-semibold text-slate-900">What this test does</h3>
                  <PlainSteps testCase={testCase} outcomes={result.step_outcomes} notes={result.step_notes} />
                </div>
                <p className="text-xs text-slate-500">
                  Page {testCase.target_identifier} · Priority {testCase.structured_definition?.priority ?? 'P2'} ·{' '}
                  {testCase.is_destructive ? 'Destructive' : 'Not destructive'}
                </p>
              </>
            ) : (
              <p className="text-slate-600">
                {testMissing ? 'The details of this test could not be loaded.' : 'Loading the test...'}
              </p>
            )}
          </section>
        </div>

        {pictures.length > 0 && (
          <section aria-label="Pictures">
            <h3 className="mb-1.5 font-semibold text-slate-900">Pictures ({pictures.length})</h3>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {pictures.map((p) => (
                <a
                  key={p.id}
                  href={p.url}
                  target="_blank"
                  rel="noreferrer"
                  className="rounded-lg border border-slate-200 bg-slate-50 p-2"
                >
                  <img src={p.url} alt={p.label} className="max-h-56 w-full rounded bg-white object-contain" />
                  <span className="mt-1 block truncate font-mono text-[11px] text-slate-600">{p.label}</span>
                </a>
              ))}
            </div>
          </section>
        )}
      </div>
    </Modal>
  );
}
