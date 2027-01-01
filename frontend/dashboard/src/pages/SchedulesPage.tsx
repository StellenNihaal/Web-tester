import { useCallback, useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { CalendarClock, Pause, Pencil, Play, Plus, RotateCw, Trash2 } from 'lucide-react';
import { listProjects, type Project } from '../api/projects';
import {
  deleteSchedule,
  listSchedules,
  runScheduleNow,
  updateSchedule,
  type TestSchedule,
} from '../api/schedulesApi';
import { formatDateTime } from '../components/dateTime';
import { placeAddress } from '../components/chat/places';
import { PageHeader } from '../components/layout/PageHeader';
import { ScheduleForm } from '../components/testing/ScheduleForm';
import { fieldsOf, scheduleText } from '../components/testing/scheduleText';
import { Badge, Button, Card, ConfirmDialog, EmptyState, LoadingState, Notice, useToast } from '../components/ui';
import { useBackgroundJobs } from '../context/BackgroundJobsContext';

/** The tests of a project, run again and again. */
export function SchedulesPage() {
  const { showToast } = useToast();
  const { refreshActiveJobs } = useBackgroundJobs();
  const [schedules, setSchedules] = useState<TestSchedule[] | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [form, setForm] = useState<TestSchedule | 'new' | null>(null);
  const [deleting, setDeleting] = useState<TestSchedule | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);

  // Opened from a project: only its schedules.
  const onlyProject = Number(useSearchParams()[0].get('project')) || null;

  const load = useCallback(async () => {
    try {
      const [s, p] = await Promise.all([listSchedules(), listProjects()]);
      setSchedules(onlyProject ? s.filter((x) => x.project_id === onlyProject) : s);
      setProjects(onlyProject ? p.filter((x) => x.id === onlyProject) : p);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The schedules could not be loaded.');
    }
  }, [onlyProject]);
  useEffect(() => {
    void load();
  }, [load]);

  const change = async (schedule: TestSchedule, work: () => Promise<TestSchedule | void>, done?: (s: TestSchedule | void) => void) => {
    setBusyId(schedule.id);
    try {
      const result = await work();
      done?.(result);
      await load();
    } catch (err) {
      showToast({ title: 'That did not work', message: err instanceof Error ? err.message : 'Unknown error', variant: 'error' });
    } finally {
      setBusyId(null);
    }
  };

  return (
    <>
      <PageHeader
        title="Test Schedules"
        description="Tests that run by themselves, as long as the worker is running."
        actions={
          <Button size="sm" icon={<Plus className="h-3.5 w-3.5" />} disabled={projects.length === 0} onClick={() => setForm('new')}>
            New Schedule
          </Button>
        }
      />
      {error && (
        <Notice tone="error" className="mb-5">
          {error}
        </Notice>
      )}
      {!schedules ? (
        !error && <LoadingState title="Loading the schedules" />
      ) : schedules.length === 0 ? (
        <EmptyState
          icon={<CalendarClock className="h-5 w-5" />}
          title="No schedules yet"
          description={projects.length ? 'Let the tests of a project run every night, and see in the morning what broke.' : 'Create a project first.'}
        />
      ) : (
        <Card>
          <ul className="divide-y divide-slate-100">
            {schedules.map((s) => {
              const project = projects.find((p) => p.id === s.project_id);
              return (
                <li key={s.id} aria-label={s.name} className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3 px-5 py-4">
                  <div className="min-w-0 flex-1 basis-72">
                    <p className="flex flex-wrap items-center gap-2 font-medium text-slate-900">
                      {s.name}
                      <Badge tone={s.is_active ? 'green' : 'neutral'}>{s.is_active ? 'Active' : 'Paused'}</Badge>
                    </p>
                    <p className="mt-0.5 text-sm text-slate-600">
                      <Link className="text-blue-700 hover:underline" to={`/?project=${s.project_id}`}>
                        {s.project_name ?? project?.name}
                      </Link>
                      {' · '}
                      {scheduleText(s)}
                    </p>
                    <p className="mt-1 text-xs text-slate-500">
                      {s.is_active ? `Next: ${formatDateTime(s.next_run_at)}` : 'Does not run while paused'}
                      {s.last_run_at && ` · Last: ${formatDateTime(s.last_run_at)}`}
                      {s.last_run_ids.map((runId) => (
                        <span key={runId}>
                          {' · '}
                          <Link className="text-blue-700 hover:underline" to={placeAddress(s.project_id, 'runs', { run: runId })}>
                            Run #{runId}
                          </Link>
                        </span>
                      ))}
                    </p>
                    {s.last_note && <p className="mt-1 text-xs text-slate-600">{s.last_note}</p>}
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <Button
                      size="sm"
                      variant="secondary"
                      disabled={busyId === s.id}
                      icon={<RotateCw className="h-3.5 w-3.5" />}
                      onClick={() =>
                        void change(
                          s,
                          () => runScheduleNow(s.id),
                          (after) => {
                            void refreshActiveJobs();
                            showToast({ title: s.name, message: after?.last_note ?? 'The tests were started.', variant: 'info' });
                          },
                        )
                      }
                    >
                      Run Now
                    </Button>
                    <Button
                      size="sm"
                      variant="secondary"
                      disabled={busyId === s.id}
                      icon={s.is_active ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
                      onClick={() => void change(s, () => updateSchedule(s.id, { ...fieldsOf(s), is_active: !s.is_active }))}
                    >
                      {s.is_active ? 'Pause' : 'Resume'}
                    </Button>
                    <Button size="sm" variant="secondary" aria-label={`Edit ${s.name}`} icon={<Pencil className="h-3.5 w-3.5" />} onClick={() => setForm(s)} />
                    <Button size="sm" variant="danger-quiet" aria-label={`Delete ${s.name}`} icon={<Trash2 className="h-3.5 w-3.5" />} onClick={() => setDeleting(s)} />
                  </div>
                </li>
              );
            })}
          </ul>
        </Card>
      )}

      {form && (
        <ScheduleForm
          schedule={form === 'new' ? null : form}
          projects={projects}
          onClose={() => setForm(null)}
          onSaved={() => {
            setForm(null);
            void load();
          }}
        />
      )}
      <ConfirmDialog
        open={deleting !== null}
        onClose={() => setDeleting(null)}
        onConfirm={() => {
          const gone = deleting;
          setDeleting(null);
          if (gone) void change(gone, () => deleteSchedule(gone.id));
        }}
        danger
        title="Delete this schedule?"
        message={`${deleting?.name ?? ''} will not run any more. The tests and their results stay.`}
        confirmLabel="Delete"
      />
    </>
  );
}
