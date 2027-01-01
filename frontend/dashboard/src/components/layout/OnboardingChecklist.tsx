import { useState } from 'react';
import { Link } from 'react-router-dom';
import { Check, ChevronRight } from 'lucide-react';
import type { ProjectOverview } from '../../api/projectHomeApi';
import { Button, Modal } from '../ui';

const HIDDEN_KEY = 'wt-checklist-hidden';

function hiddenProjects(): number[] {
  try {
    const saved: unknown = JSON.parse(window.localStorage.getItem(HIDDEN_KEY) ?? '[]');
    return Array.isArray(saved) ? saved.filter((n): n is number => typeof n === 'number') : [];
  } catch {
    return [];
  }
}

/** The first steps with a project. It goes away when all are done, or when the user hides it. */
export function OnboardingChecklist({ overview, onNavigate }: { overview: ProjectOverview; onNavigate: () => void }) {
  const id = overview.project_id;
  const [open, setOpen] = useState(false);
  const [hidden, setHidden] = useState(() => hiddenProjects().includes(id));
  const home = `/?project=${id}`;
  const steps = [
    { title: 'Create the project', hint: 'The address of your website is saved.', done: true, to: home },
    { title: 'Let me look at the website', hint: 'I open its pages and note what people can do.', done: overview.pages > 0, to: `${home}&tab=exploration` },
    { title: 'Get the first tests', hint: 'I write them for you.', done: overview.tests > 0, to: `${home}&tab=plan` },
    { title: 'Run them', hint: 'With pictures of every step and a report.', done: overview.runs > 0, to: `${home}&tab=plan` },
    { title: 'Run them again and again', hint: 'A schedule finds what breaks later.', done: overview.schedules > 0, to: `/schedules?project=${id}` },
  ];
  const done = steps.filter((s) => s.done).length;
  if (hidden || done === steps.length) return null;

  const hide = () => {
    try {
      window.localStorage.setItem(HIDDEN_KEY, JSON.stringify([...hiddenProjects(), id]));
    } catch {
      // Then it is hidden until the page is reloaded.
    }
    setOpen(false);
    setHidden(true);
  };

  return (
    <>
      <button type="button" onClick={() => setOpen(true)} className="flex w-full items-center gap-2 rounded-xl border border-white/10 bg-white/5 px-3.5 py-2.5 text-left hover:bg-white/15">
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-medium text-white">Onboarding Checklist</span>
          <span className="block truncate text-xs text-slate-400">{done === 1 ? "Let's go!" : `${done} of ${steps.length} done`}</span>
        </span>
        <ChevronRight className="h-4 w-4 shrink-0 text-slate-400" />
      </button>
      <Modal
        open={open}
        onClose={() => setOpen(false)}
        title="Onboarding Checklist"
        description={`${done} of ${steps.length} done`}
        footer={
          <Button variant="secondary" onClick={hide}>
            Hide for This Project
          </Button>
        }
      >
        <ol className="divide-y divide-slate-100">
          {steps.map((s) => (
            <li key={s.title}>
              <Link
                to={s.to}
                onClick={() => {
                  setOpen(false);
                  onNavigate();
                }}
                className="flex items-center gap-3 rounded-lg px-1 py-3 hover:bg-slate-50"
              >
                <span
                  className={`flex h-5 w-5 shrink-0 items-center justify-center rounded-full border ${s.done ? 'border-emerald-600 bg-emerald-600 text-white' : 'border-slate-300'}`}
                >
                  {s.done && <Check className="h-3 w-3" aria-label="Done" />}
                </span>
                <span className="min-w-0 flex-1">
                  <span className={`block ${s.done ? 'text-slate-500' : 'font-medium text-slate-900'}`}>{s.title}</span>
                  <span className="block text-xs text-slate-500">{s.hint}</span>
                </span>
                <ChevronRight className="h-4 w-4 shrink-0 text-slate-400" />
              </Link>
            </li>
          ))}
        </ol>
      </Modal>
    </>
  );
}
