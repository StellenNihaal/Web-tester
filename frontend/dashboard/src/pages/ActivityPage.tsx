import { useCallback, useEffect, useState } from 'react';
import { getActivity, type ActivityItem } from '../api/projectHomeApi';
import { formatDate, formatDateTime, timeAgo } from '../components/dateTime';
import { PageHeader } from '../components/layout/PageHeader';
import { ProjectPicker } from '../components/testing/ProjectPicker';
import { useSelectedProject } from '../components/testing/useSelectedProject';
import { Button, Card, EmptyState, LoadingState, Notice } from '../components/ui';

/** Who did what in a project, newest first. */
export function ActivityPage() {
  const { projects, project, loading, error: projectError, selectProject } = useSelectedProject();
  const projectId = project?.id ?? null;
  const [items, setItems] = useState<ActivityItem[] | null>(null);
  const [atEnd, setAtEnd] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (id: number, before?: number) => {
    const next = await getActivity(id, before);
    setAtEnd(next.length === 0);
    return next;
  }, []);

  useEffect(() => {
    if (!projectId) return;
    let left = false;
    setItems(null);
    setError(null);
    load(projectId)
      .then((next) => !left && setItems(next))
      .catch((err) => !left && setError(err instanceof Error ? err.message : 'The activity could not be loaded.'));
    return () => {
      left = true;
    };
  }, [projectId, load]);

  const more = async () => {
    const last = items?.at(-1);
    if (!projectId || !last) return;
    setBusy(true);
    try {
      const next = await load(projectId, last.id);
      setItems((prev) => [...(prev ?? []), ...next]);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'More could not be loaded.');
    } finally {
      setBusy(false);
    }
  };

  const days = new Map<string, ActivityItem[]>();
  for (const item of items ?? []) {
    const day = formatDate(item.created_at);
    days.set(day, [...(days.get(day) ?? []), item]);
  }

  return (
    <div className="space-y-6">
      <PageHeader title="Activity Log" description="Who did what in this project." actions={project && <ProjectPicker projects={projects} project={project} onSelect={selectProject} />} />
      {(projectError || error) && <Notice tone="error">{projectError ?? error}</Notice>}
      {!loading && !project ? (
        <EmptyState title="No project yet" description="Create a project first." />
      ) : items === null ? (
        !error && !projectError && <LoadingState title="Loading the activity" />
      ) : items.length === 0 ? (
        <EmptyState title="Nothing has happened yet" description="What you and others do in this project shows here." />
      ) : (
        <>
          {[...days].map(([day, entries]) => (
            <section key={day} aria-label={day}>
              <h2 className="mb-2 text-sm font-medium text-slate-500">{day}</h2>
              <Card>
                <ul className="divide-y divide-slate-100">
                  {entries.map((item) => (
                    <li key={item.id} className="flex items-baseline gap-4 px-5 py-3 text-sm">
                      <p className="min-w-0 flex-1 break-words text-slate-600">
                        <span className="font-medium text-slate-900">{item.who}</span> {item.text}
                      </p>
                      <span className="shrink-0 text-xs text-slate-500" title={formatDateTime(item.created_at)}>
                        {timeAgo(item.created_at)}
                      </span>
                    </li>
                  ))}
                </ul>
              </Card>
            </section>
          ))}
          {!atEnd && items.length >= 20 && (
            <div className="text-center">
              <Button variant="secondary" loading={busy} onClick={() => void more()}>
                Show Older
              </Button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
