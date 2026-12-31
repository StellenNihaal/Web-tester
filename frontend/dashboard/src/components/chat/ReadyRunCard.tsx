import { Play } from 'lucide-react';
import type { ProjectOverview } from '../../api/projectHomeApi';
import type { Project } from '../../api/projects';
import type { TestCaseRecord } from '../../api/testGeneration';
import { Button } from '../ui';
import { useSignedInRun } from './useSignedInRun';

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

/** Asks before tests start that were asked for in a message. */
export function ReadyRunCard({ ids, tests, project, overview, busy, onRun, onLeave }: { ids: number[]; tests: TestCaseRecord[]; project: Project | null; overview: ProjectOverview | null; busy: boolean; onRun: () => void; onLeave: () => void }) {
  const { run, dialog } = useSignedInRun(project, overview ? overview.login : undefined);
  const title = `Ready to run ${plural(ids.length, 'test')}`;
  const chosen = tests.filter((t) => ids.includes(t.id));
  return (
    <section aria-label={title} className="wt-card mb-3 rounded-2xl border border-slate-200 bg-white px-4 py-3.5 shadow-sm">
      {dialog}
      <p className="flex items-center gap-2 text-[15px] font-medium text-slate-900">
        <Play className="h-4 w-4 shrink-0" aria-hidden="true" />
        {title}
      </p>
      <p className="mt-0.5 break-words text-xs text-slate-500">On {project?.base_url ?? 'the website'}. They run in a real browser, and you can watch.</p>
      <div className="mt-3 flex flex-wrap justify-end gap-2">
        <Button size="sm" variant="secondary" disabled={busy} onClick={onLeave}>
          Not Now
        </Button>
        <Button size="sm" disabled={busy} onClick={() => run(chosen, `Run ${plural(ids.length, 'Test')}`, onRun)}>
          Run
        </Button>
      </div>
    </section>
  );
}
