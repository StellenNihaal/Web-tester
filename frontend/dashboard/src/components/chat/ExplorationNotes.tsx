import { useCallback, useEffect, useState } from 'react';
import { ChevronDown, ChevronUp, Sparkles } from 'lucide-react';
import { getExplorationNotes, type ExplorationNotes as Notes } from '../../api/projectHomeApi';
import type { Project } from '../../api/projects';
import { shortAgo } from '../dateTime';
import { Button } from '../ui';
import { inline } from './RichText';

const ASK_AGAIN_MS = 8000;
const TRIES = 20;

/** What the newest exploration found. Loads again when `changesWith` changes. */
export function useExplorationNotes(projectId: number | null, changesWith: unknown) {
  const [notes, setNotes] = useState<Notes | null>(null);
  const load = useCallback(async () => {
    if (!projectId) return;
    try {
      setNotes(await getExplorationNotes(projectId));
    } catch {
      // The notes that are there stay.
    }
  }, [projectId]);
  useEffect(() => {
    void load();
  }, [load, changesWith]);
  // The explanation of the AI comes a little later than the facts.
  const waiting = notes !== null && !notes.has_explanation;
  useEffect(() => {
    if (!waiting) return;
    let tries = 0;
    const timer = window.setInterval(() => {
      if (++tries >= TRIES) window.clearInterval(timer);
      if (document.visibilityState !== 'hidden') void load();
    }, ASK_AGAIN_MS);
    return () => window.clearInterval(timer);
  }, [waiting, load]);
  return notes;
}

/** The notes of the exploration, as a tester would write them down. */
export function ExplorationNotes({ project, notes, busy, onExplain }: { project: Project; notes: Notes; busy: boolean; /** Lets the AI write its explanation (again). */ onExplain: () => void }) {
  const [open, setOpen] = useState(false);
  const Icon = open ? ChevronUp : ChevronDown;
  return (
    <section aria-label="Exploration notes">
      <div className="mb-2 flex items-center justify-between gap-3">
        <h3 className="text-xs text-slate-500">Exploration Notes</h3>
        <Button size="sm" variant="secondary" disabled={busy} icon={<Sparkles className="h-3.5 w-3.5" />} onClick={onExplain}>
          {notes.has_explanation ? 'Explain Again' : 'Explain in Depth'}
        </Button>
      </div>
      <div className="wt-card overflow-hidden rounded-xl border border-slate-200 bg-white">
        <div className={`relative px-5 pt-4 ${open ? 'pb-4' : 'max-h-[26rem] overflow-hidden'}`}>
          <h4 className="text-[15px] font-medium text-slate-900">{project.name} — notes</h4>
          {notes.sections.map((s) => (
            <section key={s.title} aria-label={s.title} className="mt-4">
              <h5 className="text-sm font-semibold text-slate-900">
                {s.title}
                {s.by_ai && <span className="ml-2 rounded bg-slate-100 px-1.5 py-0.5 text-[11px] font-normal text-slate-600">Written by AI</span>}
              </h5>
              {s.items.length === 1 && s.by_ai ? (
                <p className="mt-1.5 text-sm leading-relaxed text-slate-800">{inline(s.items[0])}</p>
              ) : (
                <ul className="mt-1.5 list-disc space-y-1.5 pl-5 text-sm leading-relaxed text-slate-800 marker:text-slate-400">
                  {s.items.map((item, i) => (
                    <li key={i} className="break-words">{inline(item)}</li>
                  ))}
                </ul>
              )}
            </section>
          ))}
          {!open && <div className="pointer-events-none absolute inset-x-0 bottom-0 h-20 bg-gradient-to-t from-white" aria-hidden="true" />}
        </div>
        <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="flex w-full items-center gap-1 border-t border-slate-100 px-5 py-2.5 text-left text-xs font-medium text-slate-600 hover:bg-slate-50">
          {open ? 'Show Less' : 'Show More'} <Icon className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      </div>
      <p className="mt-1.5 text-xs text-slate-500">From the pages opened {shortAgo(notes.explored_at)}. {notes.has_explanation && 'Check what the AI wrote: it saw only these pages.'}</p>
    </section>
  );
}
