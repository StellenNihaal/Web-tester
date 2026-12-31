import { useEffect, useRef, useState, type ReactNode } from 'react';
import { BookOpen, ChartLine, ChartNoAxesColumn, Compass, FlaskConical, FolderGit2, Globe, ListChecks, Maximize2, Minimize2, PanelRight, Paperclip, Play, Plus, Settings2, SlidersHorizontal, SquareMenu, X } from 'lucide-react';
import type { ProjectOverview } from '../../api/projectHomeApi';
import { Button } from '../ui';
import { Popover } from './Popover';

/** The steps of the work are always there; the others are opened with the + menu. */
export type StepTab = 'setup' | 'exploration' | 'plan' | 'run';
export type SettingsTab = 'general' | 'environment' | 'behavior' | 'files' | 'github';
export type OpenedTab = 'sources' | 'tests' | 'runs' | 'insights' | 'test' | SettingsTab;
export type DetailsTab = StepTab | OpenedTab;

const TABS: { tab: StepTab; label: string; icon: ReactNode }[] = [
  { tab: 'setup', label: 'Setup', icon: <SlidersHorizontal className="h-4 w-4" /> },
  { tab: 'exploration', label: 'Exploration', icon: <Compass className="h-4 w-4" /> },
  { tab: 'plan', label: 'Plan', icon: <ListChecks className="h-4 w-4" /> },
  { tab: 'run', label: 'Run', icon: <Play className="h-4 w-4" /> },
];

const PAGES: { tab: OpenedTab; label: string; hint: string; icon: ReactNode }[] = [
  { tab: 'sources', label: 'Sources', hint: 'What the agent reads to understand your app. Better sources make better tests.', icon: <BookOpen className="h-4 w-4" /> },
  { tab: 'tests', label: 'Test Cases', hint: 'Every test in this project, grouped by use case, with its latest result.', icon: <SquareMenu className="h-4 w-4" /> },
  { tab: 'runs', label: 'Test Runs', hint: 'Past runs. Open one to view results or re-run.', icon: <ChartNoAxesColumn className="h-4 w-4" /> },
  { tab: 'insights', label: 'Insights', hint: "How this project's tests are doing, and what to do next.", icon: <ChartLine className="h-4 w-4" /> },
];

/** Opened with the Settings menu of the sidebar. */
export const SETTINGS: { tab: SettingsTab; label: string; icon: ReactNode }[] = [
  { tab: 'general', label: 'General', icon: <Settings2 className="h-4 w-4" /> },
  { tab: 'environment', label: 'Environment', icon: <Globe className="h-4 w-4" /> },
  { tab: 'behavior', label: 'Run Behavior', icon: <Play className="h-4 w-4" /> },
  { tab: 'files', label: 'Test Files', icon: <Paperclip className="h-4 w-4" /> },
  { tab: 'github', label: 'GitHub Action', icon: <FolderGit2 className="h-4 w-4" /> },
];

/** Opened with a click on a test of a run. */
const TEST = { tab: 'test' as const, label: 'Test', icon: <FlaskConical className="h-4 w-4" /> };
const OPENED: { tab: OpenedTab; label: string; icon: ReactNode }[] = [...PAGES, ...SETTINGS, TEST];
/** These hold a map or a browser next to a list. */
const WIDE: DetailsTab[] = ['run', 'runs', 'test'];

/** Why a tab cannot be opened yet; null when it can, and while that is not known. */
export function lockedTab(tab: DetailsTab, overview: ProjectOverview | null): string | null {
  if (!overview) return null;
  if (tab === 'tests' && overview.tests === 0) return 'Opens as soon as the first tests are written.';
  if ((tab === 'runs' || tab === 'insights') && overview.runs === 0) return 'Opens as soon as the first tests have run.';
  return null;
}

/** The tabs that an address can name. */
export const TAB_NAMES: DetailsTab[] = [...TABS, ...PAGES, TEST, ...SETTINGS].map((t) => t.tab);

/** The conversation and the panel share the page; on a small screen one of them is in view. */
export type PanelView = 'both' | 'wide' | 'hidden';

export function chatColumnClass(view: PanelView, panelInView: boolean): string {
  const width = view === 'hidden' ? 'lg:w-full' : 'lg:w-[var(--chat-width)] lg:shrink-0';
  return `min-w-0 w-full flex-col ${panelInView ? 'hidden lg:flex' : 'flex'} ${view === 'wide' ? 'lg:hidden' : ''} ${width}`;
}

function MorePages({ overview, onOpen }: { overview: ProjectOverview | null; onOpen: (tab: OpenedTab) => void }) {
  return (
    <Popover
      width={336}
      trigger={(props) => (
        <button type="button" aria-label="Open another tab" title="Open another tab" className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-100 aria-expanded:bg-slate-100" {...props}>
          <Plus className="h-4 w-4" />
        </button>
      )}
    >
      {(close) => (
        <ul aria-label="More tabs">
          {PAGES.map((p) => ({ ...p, locked: lockedTab(p.tab, overview) })).map((p) => (
            <li key={p.tab}>
              <button
                type="button"
                disabled={p.locked !== null}
                onClick={() => {
                  close();
                  onOpen(p.tab);
                }}
                className="flex w-full items-start gap-3 rounded-lg px-3 py-2.5 text-left hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-60 disabled:hover:bg-transparent"
              >
                <span className="mt-0.5 shrink-0 text-slate-600">{p.icon}</span>
                <span>
                  <span className="block text-sm font-medium text-slate-900">{p.label}</span>
                  <span className="mt-0.5 block text-xs leading-relaxed text-slate-500">{p.locked ?? p.hint}</span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </Popover>
  );
}

export interface DetailsPanelProps {
  tab: DetailsTab;
  onTab: (tab: DetailsTab) => void;
  /** Between the tabs and the content, for the tabs of the + menu. */
  bar?: ReactNode;
  tabs?: StepTab[];
  /** The name of the test that is open. */
  testTitle?: string;
  /** New tests that wait for a decision. */
  newTests?: number;
  projectId: number | null;
  overview: ProjectOverview | null;
  view: PanelView;
  onView: (view: PanelView) => void;
  inView: boolean;
  onBack: () => void;
  children: ReactNode;
}

/** The right side: Setup, Exploration, Plan and Run, and what the + menu has opened. */
export function DetailsPanel({ tab, onTab, bar, tabs, testTitle, newTests = 0, projectId, overview, view, onView, inView, onBack, children }: DetailsPanelProps) {
  const wide = view === 'wide';
  // Next to an opened tab the steps make room: only their pictures stay.
  const small = OPENED.some((p) => p.tab === tab);
  const [opened, setOpened] = useState<OpenedTab[]>([]);
  // The step to go back to when an opened tab is closed.
  const lastStep = useRef<StepTab>('setup');
  useEffect(() => {
    if (small) setOpened((prev) => (prev.includes(tab as OpenedTab) ? prev : [...prev, tab as OpenedTab]));
    else lastStep.current = tab as StepTab;
  }, [tab, small]);
  // Many tabs scroll sideways; the chosen one is always in view.
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => {
    list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView?.({ block: 'nearest', inline: 'center' });
  }, [tab, opened]);
  const close = (closed: OpenedTab) => {
    setOpened((prev) => prev.filter((t) => t !== closed));
    if (tab === closed) onTab(lastStep.current);
  };
  return (
    <section
      aria-label="Details"
      className={`min-w-0 flex-1 flex-col ${inView ? 'flex' : 'hidden lg:flex'} ${view === 'hidden' ? 'lg:hidden' : ''}`}
    >
      <div className="flex h-14 shrink-0 items-center gap-1 border-b border-slate-200 px-4">
        <div ref={list} className={`flex min-w-0 items-center gap-1 ${small ? '' : 'overflow-x-auto'}`} role="tablist" aria-label="Details">
          {/* The steps stay in view; only the opened tabs scroll. */}
          <div role="presentation" className="flex shrink-0 items-center">
          {TABS.filter((t) => !tabs || tabs.includes(t.tab)).map((t) => (
            <button
              key={t.tab}
              type="button"
              role="tab"
              aria-selected={t.tab === tab}
              aria-label={small ? t.label : undefined}
              title={small ? t.label : undefined}
              onClick={() => onTab(t.tab)}
              className={`flex items-center gap-2 whitespace-nowrap rounded-lg ${small ? 'px-2' : 'px-3'} py-1.5 text-sm transition-colors ${
                t.tab === tab ? 'bg-slate-200/70 font-medium text-slate-900' : 'text-slate-600 hover:bg-slate-100'
              }`}
            >
              <span className={small ? '' : 'max-sm:hidden'}>{t.icon}</span>
              {!small && t.label}
              {t.tab === 'plan' && newTests > 0 && <span className="text-xs font-medium text-emerald-700">+{newTests}</span>}
            </button>
          ))}
          </div>
          {opened.length > 0 && <span className="mx-1.5 h-5 w-px shrink-0 bg-slate-200" aria-hidden="true" />}
          <div role="presentation" className={`flex items-center gap-1 ${small ? 'min-w-0 overflow-x-auto' : 'shrink-0'}`}>
          {opened.map((name) => {
            const page = OPENED.find((p) => p.tab === name)!;
            const label = name === 'test' && testTitle ? testTitle : page.label;
            return (
              <span key={name} role="presentation" className={`flex items-center shrink-0 rounded-lg pr-1 transition-colors ${name === tab ? 'bg-slate-200/70' : 'hover:bg-slate-100'}`}>
                <button
                  type="button"
                  role="tab"
                  aria-selected={name === tab}
                  onClick={() => onTab(name)}
                  className={`flex items-center gap-2 whitespace-nowrap py-1.5 pl-3 pr-1.5 text-sm ${name === tab ? 'font-medium text-slate-900' : 'text-slate-600'}`}
                >
                  <span className="max-sm:hidden">{page.icon}</span>
                  <span className="max-w-44 truncate">{label}</span>
                </button>
                <button type="button" aria-label={`Close ${label}`} onClick={() => close(name)} className="rounded p-0.5 text-slate-500 hover:bg-slate-300/60">
                  <X className="h-3.5 w-3.5" />
                </button>
              </span>
            );
          })}
          </div>
        </div>
        {projectId && <MorePages overview={overview} onOpen={onTab} />}
        <Button size="sm" variant="secondary" className="ml-auto shrink-0 lg:hidden" onClick={onBack}>
          Chat
        </Button>
        <button
          type="button"
          aria-label={wide ? 'Show the conversation' : 'Use the whole width'}
          title={wide ? 'Show the conversation' : 'Use the whole width'}
          onClick={() => onView(wide ? 'both' : 'wide')}
          className="ml-auto hidden rounded-lg p-1.5 text-slate-500 hover:bg-slate-100 lg:block"
        >
          {wide ? <Minimize2 className="h-4 w-4" /> : <Maximize2 className="h-4 w-4" />}
        </button>
        <button
          type="button"
          aria-label="Hide details"
          title="Hide details"
          onClick={() => onView('hidden')}
          className="hidden rounded-lg p-1.5 text-slate-500 hover:bg-slate-100 lg:block"
        >
          <PanelRight className="h-4 w-4" />
        </button>
      </div>
      {small && bar}
      <div role="tabpanel" className="min-h-0 flex-1 overflow-y-auto">
        <div className={`mx-auto ${WIDE.includes(tab) ? 'max-w-7xl' : 'max-w-4xl'} px-5 pb-10 ${tab === 'plan' || tab === 'setup' || tab === 'exploration' ? '' : 'pt-5'}`}>{children}</div>
      </div>
    </section>
  );
}

/** In the header of the conversation: brings the panel back. */
export function ShowDetails({ view, onShow, onOpen }: { view: PanelView; onShow: () => void; onOpen: () => void }) {
  return (
    <>
      <Button size="sm" variant="secondary" className="lg:hidden" onClick={onOpen}>
        Details
      </Button>
      {view === 'hidden' && (
        <button
          type="button"
          aria-label="Show details"
          title="Show details"
          onClick={onShow}
          className="hidden rounded-lg p-1.5 text-slate-500 hover:bg-slate-100 lg:block"
        >
          <PanelRight className="h-4 w-4" />
        </button>
      )}
    </>
  );
}
