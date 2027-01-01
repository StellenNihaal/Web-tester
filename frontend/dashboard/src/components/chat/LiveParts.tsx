import { Loader2 } from 'lucide-react';
import { plainTitle } from '../testing/grouping';
import { useLivePicture, useLiveStep } from './liveFeed';

/** The browser of a running website test, as it looks now. Between two tests it says which one comes next. */
export function LivePicture({ jobId, place, small = false }: { jobId: number; /** Such as "Test 2 of 5". */ place?: string; small?: boolean }) {
  const shown = useLivePicture(jobId);
  const now = useLiveStep(jobId);
  const isOld = Boolean(now && shown && shown.testId !== null && shown.testId !== now.test_case_id);
  const words = !now
    ? { title: 'Starting the run', text: 'Opening the browser and signing in' }
    : now.phase === 'ended'
      ? { title: 'Test finished', text: now.label }
      : now.phase === 'opening' || isOld || !shown
        ? { title: plainTitle(now.title), text: now.phase === 'opening' ? now.label : 'Opening the page' }
        : null;
  return (
    <>
      {shown && <img src={shown.url} alt="What the test sees now" className={`h-full w-full object-contain object-top transition-opacity duration-300 ${words ? 'opacity-25' : ''}`} />}
      {words && !small && (
        <div role="status" className="absolute inset-0 flex items-center justify-center p-4">
          <p className="wt-card flex max-w-md items-center gap-3 rounded-xl border border-slate-200 bg-white px-4 py-3 text-sm shadow-lg">
            <Loader2 className="h-4 w-4 shrink-0 animate-spin text-slate-500" aria-hidden="true" />
            <span className="min-w-0">
              {place && <span className="block text-xs text-slate-500">{place}</span>}
              <span className="block font-medium text-slate-900">{words.title}</span>
              <span className="block text-xs text-slate-500">{words.text}</span>
            </span>
          </p>
        </div>
      )}
      {words && small && !shown && <p className="absolute inset-0 flex items-center justify-center text-xs text-slate-500">Opening the browser</p>}
    </>
  );
}
