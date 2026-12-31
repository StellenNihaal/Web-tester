import { useEffect, useRef, useState } from 'react';
import { getLiveStep, liveViewUrl, type LiveStep } from '../../api/chatApi';

const PICTURE_MS = 300;
const STEP_MS = 700;

/** What a running test does right now; null between two tests and without a job. */
export function useLiveStep(jobId: number | null | undefined): LiveStep | null {
  const [now, setNow] = useState<LiveStep | null>(null);
  useEffect(() => {
    if (!jobId) return;
    let left = false;
    let timer: number | undefined;
    const ask = async () => {
      try {
        const step = document.visibilityState === 'hidden' ? null : await getLiveStep(jobId);
        if (!left && step) setNow(step);
      } catch {
        // The run itself says when something is wrong.
      }
      if (!left) timer = window.setTimeout(() => void ask(), STEP_MS);
    };
    void ask();
    return () => {
      left = true;
      window.clearTimeout(timer);
      setNow(null);
    };
  }, [jobId]);
  return now;
}

/** The browser of a running website test, as it looks now. */
export function LivePicture({ jobId, slow = false }: { jobId: number; /** For a small picture. */ slow?: boolean }) {
  const [tick, setTick] = useState(0);
  const [seen, setSeen] = useState(false);
  // The next picture is asked for when this one is there, so a slow connection is not flooded.
  const next = useRef<number | undefined>(undefined);
  const askAgain = (ms: number) => {
    window.clearTimeout(next.current);
    next.current = window.setTimeout(() => setTick((n) => n + 1), ms);
  };
  useEffect(() => () => window.clearTimeout(next.current), []);
  return (
    <>
      {!seen && <p className="absolute inset-0 flex items-center justify-center text-sm text-slate-500">Opening the browser</p>}
      <img
        src={liveViewUrl(jobId, tick)}
        alt="What the test sees now"
        onLoad={() => {
          setSeen(true);
          askAgain(slow ? PICTURE_MS * 3 : PICTURE_MS);
        }}
        onError={() => askAgain(1000)}
        className={`h-full w-full object-contain object-top ${seen ? '' : 'invisible'}`}
      />
    </>
  );
}
