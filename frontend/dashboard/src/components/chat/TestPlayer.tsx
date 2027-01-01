import { useRef, useState, type ReactNode } from 'react';
import { Check, Expand, Globe, Loader2, MousePointerClick, Pause, Play, SkipBack, SkipForward, Video, X } from 'lucide-react';
import { placeOf, segmentsOf, type Action, type StepState } from './testActions';

const SEGMENT: Record<StepState, string> = {
  passed: 'bg-emerald-100 text-emerald-950 hover:bg-emerald-200',
  failed: 'bg-red-200 text-red-950 hover:bg-red-300',
  error: 'bg-amber-200 text-amber-950 hover:bg-amber-300',
  now: 'bg-sky-200 text-sky-950',
  next: 'bg-slate-100 text-slate-600',
  not_run: 'bg-slate-100 text-slate-600',
};
const SPEEDS = [1, 1.5, 2, 0.5];

function Mark({ state }: { state: StepState }) {
  const [Icon, color] = state === 'now' ? [Loader2, 'bg-sky-500'] : state === 'failed' ? [X, 'bg-red-500'] : state === 'error' ? [X, 'bg-amber-500'] : [Check, 'bg-emerald-500'];
  return (
    <span className={`flex h-4 w-4 shrink-0 items-center justify-center rounded ${color}`}>
      <Icon className={`h-3 w-3 text-white ${state === 'now' ? 'animate-spin' : ''}`} aria-hidden="true" />
    </span>
  );
}

function Tool({ label, onClick, disabled, pressed, children }: { label: string; onClick: () => void; disabled?: boolean; pressed?: boolean; children: ReactNode }) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      aria-pressed={pressed}
      disabled={disabled}
      onClick={onClick}
      className={`flex h-7 min-w-7 items-center justify-center rounded-md px-1 text-xs text-slate-800 hover:bg-slate-100 disabled:text-slate-300 disabled:hover:bg-transparent ${pressed ? 'bg-white shadow-sm' : ''}`}
    >
      {children}
    </button>
  );
}

export interface TestPlayerProps {
  site: string;
  address: string;
  badge?: ReactNode;
  /** The recording. */
  video?: string;
  /** Instead of a recording: the live browser, a picture, or why there is none. */
  picture: ReactNode;
  actions: Action[];
  /** It runs now, so the newest step is the one to show. */
  live?: boolean;
  /** The times of the steps were measured in the recording. */
  exact: boolean;
  sentences: string[];
  moments: { network: number[]; console: number[] };
}

/** The browser of the test: its recording with the step that is on, and a timeline to jump in. */
export function TestPlayer({ site, address, badge, video, picture, actions, live = false, exact, sentences, moments }: TestPlayerProps) {
  const stage = useRef<HTMLDivElement>(null);
  const film = useRef<HTMLVideoElement>(null);
  const [duration, setDuration] = useState<number | null>(null);
  const [chosen, setChosen] = useState<number | null>(null);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);
  // By steps, or as a plain video with the controls of the browser.
  const [plain, setPlain] = useState(false);

  const segments = segmentsOf(actions, exact, duration);
  const wrong = actions.find((a) => a.status === 'failed' || a.status === 'error');
  const now = actions.find((a) => a.status === 'now');
  const step = now?.step ?? (live ? actions[actions.length - 1]?.step : null) ?? chosen ?? wrong?.step ?? actions[0]?.step ?? null;
  const index = segments.findIndex((s) => s.step === step);
  const current = actions.find((a) => a.step === step);

  const show = (to: number) => {
    const segment = segments[to];
    if (!segment) return;
    setChosen(segment.step);
    if (film.current) film.current.currentTime = segment.start;
  };
  const toggle = () => {
    const el = film.current;
    if (!el) return;
    if (!el.paused) {
      el.pause();
      return;
    }
    // A failed last step is shown at the very end. From there, playing starts over.
    if (el.duration - el.currentTime < 0.5) el.currentTime = 0;
    void el.play()?.catch(() => undefined);
  };
  const faster = () => {
    const next = SPEEDS[(SPEEDS.indexOf(speed) + 1) % SPEEDS.length];
    setSpeed(next);
    if (film.current) film.current.playbackRate = next;
  };

  return (
    <div className="flex min-h-0 flex-col @3xl:flex-[2]">
      <p className="flex shrink-0 items-center gap-2 border-b border-slate-100 px-3 py-2 text-xs">
        <Globe className="h-3.5 w-3.5 shrink-0 text-slate-500" aria-hidden="true" />
        <span className="shrink-0 font-medium text-slate-900">{site}</span>
        <span className="min-w-0 flex-1 truncate text-slate-500" title={address}>
          {address.replace(/^https?:\/\//, '')}
        </span>
        {badge}
      </p>
      <div ref={stage} className="relative aspect-[16/10] min-h-40 overflow-hidden bg-slate-100 @3xl:aspect-auto @3xl:flex-1">
        {video ? (
          <video
            ref={film}
            src={video}
            aria-label="Recording of the test"
            controls={plain}
            muted
            playsInline
            preload="auto"
            onLoadedMetadata={(e) => {
              const el = e.currentTarget;
              const length = Number.isFinite(el.duration) ? el.duration : null;
              setDuration(length);
              // The picture at the end of the step that matters: where it went wrong, or how it began.
              const first = segmentsOf(actions, exact, length).find((s) => s.step === step);
              if (first) el.currentTime = Math.max(first.start, first.end - 0.1);
            }}
            onPlay={() => setPlaying(true)}
            onPause={() => setPlaying(false)}
            onTimeUpdate={(e) => {
              if (e.currentTarget.paused) return;
              const at = e.currentTarget.currentTime;
              setChosen(([...segments].reverse().find((s) => at >= s.start) ?? segments[0])?.step ?? null);
            }}
            className="absolute inset-0 h-full w-full object-contain"
          />
        ) : (
          picture
        )}
        {!plain && current && (
          <p className="pointer-events-none absolute inset-x-3 bottom-3 flex justify-center">
            <span className="flex max-w-[calc(100%-5rem)] items-center gap-2 rounded-lg bg-slate-900/90 px-3 py-2 text-xs text-white shadow-lg">
              <Mark state={current.status} />
              <span className="shrink-0 tabular-nums opacity-60">#{current.step}</span>
              <span className="truncate">{sentences[current.step - 1] ?? 'A step of an older version of this test'}</span>
            </span>
          </p>
        )}
        {!plain && (
          <button
            type="button"
            aria-label="Full screen"
            title="Full screen"
            onClick={() => (document.fullscreenElement ? void document.exitFullscreen() : void stage.current?.requestFullscreen?.()?.catch(() => undefined))}
            className="absolute bottom-3 right-3 flex h-8 w-8 items-center justify-center rounded-lg bg-slate-900/90 text-white hover:bg-slate-900"
          >
            <Expand className="h-4 w-4" />
          </button>
        )}
      </div>
      {segments.length > 0 && (
        <div className="shrink-0 border-b border-slate-100 px-3 pb-2 pt-1.5">
          <div className="flex items-center gap-1">
            <Tool label="Step before" disabled={live || Boolean(now) || index <= 0} onClick={() => show(index - 1)}>
              <SkipBack className="h-3.5 w-3.5" />
            </Tool>
            <Tool label={playing ? 'Pause' : 'Play'} disabled={!video} onClick={toggle}>
              {playing ? <Pause className="h-4 w-4 fill-current" /> : <Play className="h-4 w-4 fill-current" />}
            </Tool>
            <Tool label="Next step" disabled={live || Boolean(now) || index >= segments.length - 1} onClick={() => show(index + 1)}>
              <SkipForward className="h-3.5 w-3.5" />
            </Tool>
            <span className="ml-1 text-xs tabular-nums text-slate-600">
              {step ?? 0} / {Math.max(sentences.length, segments.length)}
            </span>
            {video && (
              <span className="ml-auto flex items-center gap-1">
                <Tool label={`Speed: ${speed} times`} onClick={faster}>
                  {speed}×
                </Tool>
                <span className="flex rounded-lg bg-slate-100 p-0.5">
                  <Tool label="Show the steps" pressed={!plain} onClick={() => setPlain(false)}>
                    <MousePointerClick className="h-3.5 w-3.5" />
                  </Tool>
                  <Tool label="Show the plain video" pressed={plain} onClick={() => setPlain(true)}>
                    <Video className="h-3.5 w-3.5" />
                  </Tool>
                </span>
              </span>
            )}
          </div>
          <div className="mt-1 grid grid-cols-[3.25rem_minmax(0,1fr)] items-center gap-y-1 text-[10px] leading-none text-slate-500">
            <span />
            <ol aria-label="Timeline" className="flex h-4 gap-0.5">
              {segments.map((s, i) => (
                <li key={s.step} style={{ flexGrow: s.to - s.from }} className="min-w-0 basis-0">
                  <button
                    type="button"
                    aria-label={`Step ${s.step}, ${(s.end - s.start).toFixed(1)} seconds`}
                    aria-current={s.step === step ? 'step' : undefined}
                    title={`#${s.step} ${sentences[s.step - 1] ?? ''}`}
                    onClick={() => show(i)}
                    className={`h-full w-full overflow-hidden rounded-sm font-medium ${SEGMENT[s.status]} ${s.step === step ? 'outline-2 -outline-offset-1 outline-slate-900' : ''}`}
                  >
                    {s.step}
                  </button>
                </li>
              ))}
            </ol>
            {(
              [
                ['Network', moments.network, 'bg-slate-500'],
                ['Console', moments.console, 'bg-orange-600'],
              ] as const
            ).map(([name, times, color]) => (
              <div key={name} className="contents">
                <span>{name}</span>
                <span role="img" aria-label={`${name}: ${times.length} moments${exact ? '' : ', approximate'}`} title={exact ? undefined : 'Approximate: this result is from before exact times were saved'} className="relative block h-2">
                  {times.map((t, i) => (
                    <span key={i} className={`absolute top-0 h-2 w-0.5 ${color}`} style={{ left: `min(calc(100% - 2px), ${(placeOf(t, segments) * 100).toFixed(2)}%)` }} />
                  ))}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
