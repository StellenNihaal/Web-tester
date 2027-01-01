import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { getCodeAnalysis, listCodeAnalyses, type CodeAnalysis } from '../../api/codeApi';
import { formatDateTime } from '../dateTime';
import { Button } from '../ui';
import { usePlaces } from './places';

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

/** What was read from the code of the project. */
export function CodeNotes({ projectId, changesWith, onAdd }: { projectId: number; changesWith: unknown; onAdd: () => void }) {
  const place = usePlaces(projectId);
  const [code, setCode] = useState<CodeAnalysis | null>(null);
  useEffect(() => {
    let left = false;
    listCodeAnalyses(projectId)
      .then((all) => (all[0] ? getCodeAnalysis(all[0].id) : null))
      .then((newest) => !left && setCode(newest))
      .catch(() => undefined); // The tab of the code says what is wrong.
    return () => {
      left = true;
    };
  }, [projectId, changesWith]);

  const routes = code?.results?.routes ?? [];
  const serious = (code?.results?.findings ?? []).filter((f) => f.severity === 'critical' || f.severity === 'high');
  return (
    <section aria-label="Code">
      <h3 className="mb-2 text-xs text-slate-500">Code</h3>
      {!code ? (
        <div className="flex items-center justify-between gap-4 rounded-xl border border-dashed border-slate-300 px-5 py-3.5">
          <p className="text-sm text-slate-500">No repository yet. Give me one, and what I read in the code shows here.</p>
          <Button size="sm" variant="secondary" onClick={onAdd}>
            Add
          </Button>
        </div>
      ) : (
        <div className="wt-card rounded-xl border border-slate-200 bg-white px-5 py-4 text-sm text-slate-800">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h4 className="text-[15px] font-medium text-slate-900">{code.source_name}</h4>
            <Link to={place('code')} className="text-xs font-medium text-blue-700 hover:underline">
              All details
            </Link>
          </div>
          <p className="text-xs text-slate-500">Read {formatDateTime(code.created_at)}</p>
          <ul className="mt-3 list-disc space-y-1.5 pl-5 marker:text-slate-400">
            <li>
              {plural(code.files_checked, 'file')}
              {code.results.languages.length > 0 && `: ${code.results.languages.slice(0, 5).map((l) => `${l.name} (${l.files})`).join(', ')}`}
              {code.results.frameworks.length > 0 && `. Built with ${code.results.frameworks.join(', ')}`}.
            </li>
            <li>
              {plural(routes.length, 'address')} in the code, {routes.filter((r) => r.auth_required).length} of them behind a login
              {routes.length > 0 && (
                <>
                  {': '}
                  {routes.slice(0, 8).map((r, i) => (
                    <span key={i}>
                      {i > 0 && ', '}
                      <code className="break-all rounded bg-slate-100 px-1 py-0.5 font-mono text-[0.88em]">{r.method} {r.path}</code>
                    </span>
                  ))}
                  {routes.length > 8 && ` and ${routes.length - 8} more`}
                </>
              )}
              .
            </li>
            {serious.slice(0, 5).map((f, i) => (
              <li key={i}>
                <span className="font-medium text-slate-900">{f.title}</span> in <code className="break-all rounded bg-slate-100 px-1 py-0.5 font-mono text-[0.88em]">{f.file}:{f.line}</code>. {f.why}
              </li>
            ))}
            {serious.length > 5 && <li>and {serious.length - 5} more serious findings</li>}
          </ul>
        </div>
      )}
    </section>
  );
}
