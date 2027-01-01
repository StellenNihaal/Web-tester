import { useEffect, useRef, useState } from 'react';
import { Maximize, Minus, Play, Plus } from 'lucide-react';
import type { TestResultRecord } from '../../api/executions';
import { LiveBadge } from './BrowserFrame';
import { LivePicture } from './LiveParts';
import { layout, picturesOf } from './pageFlow';

const WIDTH = 200;
const HEIGHT = 156;
const GAP_X = 84;
const GAP_Y = 44;
const LEFT = 84;
const TOP = 40;

export interface PageMapProps {
  paths: { key: string; title: string; pages: string[] }[];
  results: TestResultRecord[];
  /** The test whose way is shown. */
  traced: string | null;
  /** The page and the test that the browser is at now. */
  live: { jobId: number; path: string; title: string } | null;
}

/** The pages that the tests of a run go through, with the ways between them. */
export function PageMap({ paths, results, traced, live }: PageMapProps) {
  const box = useRef<HTMLDivElement>(null);
  const [zoom, setZoom] = useState(1);
  const chosen = useRef(false);
  const shown = live && !paths.some((p) => p.pages.includes(live.path)) ? [...paths, { key: 'live', title: live.title, pages: [live.path] }] : paths;
  const flow = layout(shown);
  const pictures = picturesOf(results);
  const width = LEFT + flow.columns * (WIDTH + GAP_X);
  const height = TOP * 2 + flow.rows * (HEIGHT + GAP_Y);
  const place = new Map(flow.nodes.map((n) => [n.path, { x: LEFT + n.column * (WIDTH + GAP_X), y: TOP + n.row * (HEIGHT + GAP_Y) }]));
  const start = { x: 30, y: TOP + HEIGHT / 2 };
  const way = traced ? (shown.find((p) => p.key === traced)?.pages ?? []) : null;
  const change = (by: number) => {
    chosen.current = true;
    setZoom((z) => Math.min(1.6, Math.max(0.4, Math.round((z + by) * 10) / 10)));
  };
  const fit = (smallest = 0.4) => {
    const el = box.current;
    if (el?.clientWidth) setZoom(Math.max(smallest, Math.min(1, el.clientWidth / width, el.clientHeight / height)));
  };
  // Until the user zooms, everything is in view as far as it can still be read.
  useEffect(() => {
    if (!chosen.current) fit(0.6);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only a map of another size needs another fit
  }, [width, height]);

  return (
    <div className="relative min-w-0">
      <div className="wt-card absolute left-3 top-3 z-10 flex items-center rounded-lg border border-slate-200 bg-white p-0.5 text-slate-600">
        {(
          [
            ['Smaller', () => change(-0.2), Minus],
            ['Larger', () => change(0.2), Plus],
            ['Show everything', () => fit(), Maximize],
          ] as const
        ).map(([label, onClick, Icon]) => (
          <button key={label} type="button" aria-label={label} title={label} onClick={onClick} className="rounded-md p-1.5 hover:bg-slate-100">
            <Icon className="h-3.5 w-3.5" />
          </button>
        ))}
      </div>
      <div
        ref={box}
        role="group"
        aria-label="Map of the pages"
        tabIndex={0}
        className="h-[27rem] overflow-auto rounded-xl border border-slate-200 bg-slate-50 bg-[radial-gradient(#d6d6d0_1px,transparent_1px)] [background-size:18px_18px]"
      >
        <div style={{ width: width * zoom, height: height * zoom }}>
          <div className="relative origin-top-left" style={{ width, height, transform: `scale(${zoom})` }}>
            <svg className="absolute inset-0" width={width} height={height} aria-hidden="true">
              <circle cx={start.x} cy={start.y} r={6} className="fill-slate-700" />
              {flow.edges.map((e) => {
                const to = place.get(e.to)!;
                const from = e.from ? place.get(e.from)! : null;
                const x1 = from ? from.x + WIDTH : start.x + 6;
                const y1 = from ? from.y + HEIGHT / 2 : start.y;
                const y2 = to.y + HEIGHT / 2;
                // A way back runs below the pages.
                const back = from !== null && to.x <= from.x;
                const path = back
                  ? `M ${from.x + WIDTH / 2} ${from.y + HEIGHT} C ${from.x + WIDTH / 2} ${from.y + HEIGHT + 34}, ${to.x + WIDTH / 2} ${to.y + HEIGHT + 34}, ${to.x + WIDTH / 2} ${to.y + HEIGHT}`
                  : `M ${x1} ${y1} C ${x1 + GAP_X / 2} ${y1}, ${to.x - GAP_X / 2} ${y2}, ${to.x} ${y2}`;
                const on = traced !== null && e.tests.includes(traced);
                return (
                  <path
                    key={`${e.from}>${e.to}`}
                    d={path}
                    fill="none"
                    strokeWidth={on ? 3 : 1.5}
                    className={on ? 'stroke-emerald-600' : traced ? 'stroke-slate-200' : 'stroke-slate-400'}
                  />
                );
              })}
            </svg>
            {flow.nodes.map((n) => {
              const at = place.get(n.path)!;
              const isLive = live?.path === n.path;
              const picture = pictures.get(n.path);
              return (
                <figure
                  key={n.path}
                  style={{ left: at.x, top: at.y, width: WIDTH, height: HEIGHT }}
                  className={`wt-card absolute flex flex-col rounded-xl border bg-white transition-opacity ${isLive ? 'border-emerald-600 ring-2 ring-emerald-600/20' : 'border-slate-200'} ${way && !way.includes(n.path) ? 'opacity-35' : ''}`}
                >
                  {isLive && (
                    <span className="absolute -top-3 left-2 z-10 flex max-w-[95%] items-center gap-1 rounded-full bg-slate-900 px-2 py-0.5 text-[11px] text-white">
                      <Play className="h-2.5 w-2.5 shrink-0 fill-current" aria-hidden="true" />
                      <span className="truncate">{live.title}</span>
                    </span>
                  )}
                  <span className="relative min-h-0 flex-1 overflow-hidden rounded-t-xl border-b border-slate-200 bg-slate-50">
                    {isLive ? (
                      <LivePicture jobId={live.jobId} small />
                    ) : picture ? (
                      <img src={`/api/api/v1/evidence/${picture}`} alt="" loading="lazy" className="h-full w-full object-cover object-top" />
                    ) : (
                      <span className="flex h-full items-center justify-center text-xs text-slate-500">No picture yet</span>
                    )}
                    {isLive && (
                      <span className="absolute right-1.5 top-1.5">
                        <LiveBadge />
                      </span>
                    )}
                  </span>
                  <figcaption className="px-2.5 py-1.5">
                    <span className="block truncate text-xs font-medium text-slate-900" title={n.path}>{n.path}</span>
                    <span className="block text-[11px] text-slate-500">{n.tests} test{n.tests === 1 ? '' : 's'}</span>
                  </figcaption>
                </figure>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
}
