import { Layers } from 'lucide-react';
import type { ProjectOverview } from '../../api/projectHomeApi';

/** Below the message field: the project, and how its tests are doing. */
export function ProjectLine({ name, overview }: { name: string; overview: ProjectOverview | null }) {
  const latest = overview?.latest;
  const ran = latest ? latest.passed + latest.failed + latest.blocked : 0;
  return (
    <p className="mt-2.5 flex items-center gap-1.5 px-1 text-xs text-slate-500">
      <Layers className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      <span className="min-w-0 flex-1 truncate">{name}</span>
      {overview && overview.tests > 0 && (
        <span className="shrink-0 tabular-nums">
          {ran > 0 && latest ? `${latest.passed} of ${ran} passing` : `${overview.tests} test${overview.tests === 1 ? '' : 's'}`}
        </span>
      )}
    </p>
  );
}
