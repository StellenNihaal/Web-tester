import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import type { Project } from '../../api/projects';
import { listSchedules, type TestSchedule } from '../../api/schedulesApi';
import { shortDateTime } from '../dateTime';
import { scheduleText } from '../testing/scheduleText';
import { Badge, Button, Select } from '../ui';
import { DEVICES } from './devices';
import { SettingsBox, SettingsCard, SettingsPage, SettingsRow, Switch } from './SettingsParts';
import { useSaveProject } from './useSaveProject';

const valuesOf = (p: Project) => ({ login_once_per_run: p.login_once_per_run !== false, device: p.device ?? 'full_hd', auto_run_new_tests: Boolean(p.auto_run_new_tests) });

/** How and when tests run, and what never runs. */
export function RunBehavior({ project, onProject }: { project: Project; onProject: (project: Project) => void }) {
  const { saving, save } = useSaveProject(project, onProject);
  const [values, setValues] = useState(() => valuesOf(project));
  const [schedules, setSchedules] = useState<TestSchedule[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const isLive = project.environment_type === 'production';
  const set = (change: Partial<typeof values>) => setValues((now) => ({ ...now, ...change }));
  const changed = JSON.stringify(values) !== JSON.stringify(valuesOf(project));

  useEffect(() => {
    let left = false;
    listSchedules()
      .then((all) => !left && setSchedules(all.filter((s) => s.project_id === project.id)))
      .catch((err) => !left && setError(err instanceof Error ? err.message : 'The schedules could not be loaded.'));
    return () => {
      left = true;
    };
  }, [project.id]);

  return (
    <SettingsPage title="Run Behavior">
      <SettingsBox label="How tests run">
        <SettingsRow
          title="Log in once per run"
          text="Sign in once at the start of each run, or keep a login that still works, and use it for every test. Leave this on if your app limits sign-ins or locks accounts. Off: each test signs in again, which takes longer."
        >
          <Switch label="Log in once per run" checked={values.login_once_per_run} onChange={(on) => set({ login_once_per_run: on })} />
        </SettingsRow>
        <SettingsRow title="Device" text="The browser size every test and exploration runs at. A narrow window shows the layout for small screens, but it is still a desktop browser, without touch.">
          <div className="w-full sm:w-72">
            <Select aria-label="Device" value={values.device} onChange={(e) => set({ device: e.target.value })} options={DEVICES.map((d) => ({ value: d.value, label: `${d.label}  ${d.size}` }))} />
          </div>
        </SettingsRow>
        <SettingsRow
          title="Run important new tests by themselves"
          text={`Right after they are written, up to 20 at once. Switching this on starts critical and important tests${isLive ? '.' : ', also those that change data.'} The others run when you start them.`}
        >
          <Switch label="Run important new tests by themselves" checked={values.auto_run_new_tests} onChange={(on) => set({ auto_run_new_tests: on })} />
        </SettingsRow>
        <div className="flex justify-end py-4">
          <Button loading={saving} disabled={!changed} onClick={() => void save(values)}>
            Save Changes
          </Button>
        </div>
      </SettingsBox>

      <SettingsCard
        title="Schedules"
        text="The tests, again and again at fixed times."
        action={
          <Link to={`/schedules?project=${project.id}`} className="rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100">
            {schedules?.length ? 'Change Schedules' : 'Add a Schedule'}
          </Link>
        }
      >
        {error ? (
          <p className="text-sm text-red-700">{error}</p>
        ) : schedules?.length === 0 ? (
          <p className="text-sm text-slate-500">None yet.</p>
        ) : (
          <ul className="divide-y divide-slate-100 text-sm">
            {schedules?.map((s) => (
              <li key={s.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2.5">
                <span className="font-medium text-slate-900">{s.name}</span>
                <span className="min-w-0 flex-1 text-slate-500">{scheduleText(s)}</span>
                {s.is_active ? <span className="text-xs text-slate-500">next {shortDateTime(s.next_run_at)}</span> : <Badge tone="neutral">Off</Badge>}
              </li>
            ))}
          </ul>
        )}
      </SettingsCard>

      <SettingsCard title="Always so" text="These rules protect your website and cannot be switched off.">
        <ul className="list-disc space-y-1.5 pl-5 text-sm text-slate-800 marker:text-slate-400">
          <li>New and changed tests are approved by themselves. Rejected tests never run.</li>
          <li>{isLive ? 'This is the live site: tests that change data never run.' : 'Tests that change data run only after you confirm them.'}</li>
          <li>Schedules and the GitHub Action leave out tests that change data.</li>
          <li>The agent never changes what a test expects just to make it pass.</li>
        </ul>
      </SettingsCard>
    </SettingsPage>
  );
}
