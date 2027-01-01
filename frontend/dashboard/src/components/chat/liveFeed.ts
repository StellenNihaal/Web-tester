import { useCallback, useSyncExternalStore } from 'react';
import { getLiveStep, readLiveFilm, type LivePictureData, type LiveStep } from '../../api/chatApi';

const AGAIN_MS = 50;
const RETRY_MS = 1000;
/** Kept so long after the last one looked: the next test takes the place of the one before without a gap. */
const KEEP_MS = 2000;

export interface Shown {
  url: string;
  /** The test that the picture belongs to. */
  testId: number | null;
}

interface Feed<T> {
  read: () => T | null;
  subscribe: (tell: () => void) => () => void;
}

const pause = (ms: number) => new Promise((done) => window.setTimeout(done, ms));

/** Listens to the server again and again while somebody looks, and keeps the newest value for everybody who looks. */
function feed<T>(listen: (before: T | null, push: (value: T) => void, signal: AbortSignal) => Promise<void>, drop: (value: T) => void, onEnd: () => void): Feed<T> {
  const readers = new Set<() => void>();
  const stop = new AbortController();
  let value: T | null = null;
  let ending: number | undefined;
  let started = false;
  const push = (next: T) => {
    if (stop.signal.aborted) return drop(next);
    const before = value;
    value = next;
    readers.forEach((tell) => tell());
    if (before !== null) drop(before);
  };
  const run = async () => {
    while (!stop.signal.aborted) {
      try {
        if (document.visibilityState === 'hidden') await pause(RETRY_MS);
        else await listen(value, push, stop.signal);
        await pause(AGAIN_MS);
      } catch {
        await pause(RETRY_MS); // The run itself says when something is wrong.
      }
    }
    if (value !== null) drop(value);
  };
  return {
    read: () => value,
    subscribe: (tell) => {
      window.clearTimeout(ending);
      readers.add(tell);
      if (!started) {
        started = true;
        void run();
      }
      return () => {
        readers.delete(tell);
        if (readers.size > 0) return;
        ending = window.setTimeout(() => {
          stop.abort();
          onEnd();
        }, KEEP_MS);
      };
    },
  };
}

const steps = new Map<number, Feed<LiveStep>>();
const pictures = new Map<number, Feed<Shown>>();

function stepsOf(jobId: number): Feed<LiveStep> {
  let known = steps.get(jobId);
  if (!known) {
    known = feed<LiveStep>(
      async (before, push) => {
        const next = await getLiveStep(jobId, before?.version || '0');
        if (next) push(next);
      },
      () => undefined,
      () => steps.delete(jobId),
    );
    steps.set(jobId, known);
  }
  return known;
}

/** Ready to be painted, so that the picture before stays until this one can take its place. */
async function prepared({ picture, testId }: LivePictureData): Promise<Shown> {
  const url = URL.createObjectURL(picture);
  const image = new Image();
  image.src = url;
  await image.decode?.().catch(() => undefined);
  return { url, testId };
}

function picturesOf(jobId: number): Feed<Shown> {
  let known = pictures.get(jobId);
  if (!known) {
    known = feed<Shown>(
      async (_, push, signal) => {
        let waiting: LivePictureData | null = null;
        let busy: Promise<void> | null = null;
        const work = async () => {
          while (waiting) {
            const next: LivePictureData = waiting;
            waiting = null;
            push(await prepared(next));
          }
          busy = null;
        };
        // One after the other; what came in the meantime is left out, except for the last.
        await readLiveFilm(jobId, (picture) => {
          waiting = picture;
          busy ??= work();
        }, signal);
        await busy;
      },
      // The page may still paint it in this moment.
      (old) => void window.setTimeout(() => URL.revokeObjectURL(old.url), 1000),
      () => pictures.delete(jobId),
    );
    pictures.set(jobId, known);
  }
  return known;
}

function useFeed<T>(of: (jobId: number) => Feed<T>, jobId: number | null | undefined): T | null {
  const subscribe = useCallback((tell: () => void) => (jobId ? of(jobId).subscribe(tell) : () => undefined), [of, jobId]);
  const read = useCallback(() => (jobId ? of(jobId).read() : null), [of, jobId]);
  return useSyncExternalStore(subscribe, read);
}

/** What a run does right now: its test and step, or the test that comes next. null before the first and without a job. */
export const useLiveStep = (jobId: number | null | undefined) => useFeed(stepsOf, jobId);
/** The newest picture of the browser of a run. */
export const useLivePicture = (jobId: number | null | undefined) => useFeed(picturesOf, jobId);
