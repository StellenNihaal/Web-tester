import { useCallback, useEffect, useState } from 'react';
import { ChevronRight, Globe, Plus } from 'lucide-react';
import { sessionsChanged } from '../../api/chatApi';
import {
  addEnvironment,
  changeEnvironment,
  deleteEnvironment,
  listEnvironments,
  makeDefaultEnvironment,
  type Environment,
  type EnvironmentPayload,
} from '../../api/environmentsApi';
import { updateProject, type Project } from '../../api/projects';
import { BarAction } from '../chat/BarAction';
import { ProjectLogins } from '../projects/ProjectLogins';
import { Badge, Button, ConfirmDialog, LoadingState, Modal, Notice, useToast } from '../ui';
import { EnvironmentForm } from './EnvironmentForm';
import { SettingsPage } from './SettingsParts';

const LOGIN = { password: 'Email and password login', live: 'Google / SSO login' };

/** Where the tests run, and who they are logged in as. */
export function EnvironmentSettings({ project, onProject }: { project: Project; onProject: (project: Project) => void }) {
  const { showToast } = useToast();
  const [list, setList] = useState<Environment[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [openName, setOpenName] = useState<string | null>(null);
  const [asking, setAsking] = useState<{ what: 'default' | 'delete'; env: Environment } | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setList(await listEnvironments(project.id));
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The environments could not be loaded.');
    }
  }, [project.id]);
  useEffect(() => {
    void load();
  }, [load]);

  const act = async (work: () => Promise<unknown>, done: string) => {
    setBusy(true);
    try {
      await work();
      await load();
      sessionsChanged(); // the overview counts them
      showToast({ title: done, variant: 'success' });
      return true;
    } catch (err) {
      showToast({ title: 'That did not work', message: err instanceof Error ? err.message : 'Try again.', variant: 'error' });
      return false;
    } finally {
      setBusy(false);
      setAsking(null);
    }
  };
  const save = async (env: Environment, payload: EnvironmentPayload) => {
    const id = env.id;
    const ok = await act(async () => {
      if (id !== null) return changeEnvironment(project.id, id, payload);
      const { name, ...addresses } = payload;
      onProject(await updateProject(project.id, { ...addresses, environment_name: name }));
    }, 'Saved');
    if (ok) setOpenName(payload.name);
  };

  if (!list) return error ? <Notice tone="error">{error}</Notice> : <LoadingState title="Loading the environments" />;
  return (
    <SettingsPage title="Environment">
      <BarAction>
        <Button size="sm" icon={<Plus className="h-4 w-4" />} onClick={() => setAdding(true)}>
          Add Environment
        </Button>
      </BarAction>
      {error && <Notice tone="error">{error}</Notice>}
      <ul aria-label="Environments" className="space-y-3">
        {list.map((env) => {
          const open = openName === env.name;
          return (
            <li key={env.name} className="wt-card rounded-xl border border-slate-200 bg-white">
              <button type="button" aria-expanded={open} onClick={() => setOpenName(open ? null : env.name)} className="flex w-full items-center gap-3 rounded-xl p-4 text-left hover:bg-slate-50">
                <span className="rounded-lg border border-slate-200 p-2.5 text-slate-600">
                  <Globe className="h-4 w-4" aria-hidden="true" />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="flex flex-wrap items-center gap-2 text-sm font-medium text-slate-900">
                    {env.name}
                    {env.is_default && <Badge tone="neutral">Default</Badge>}
                    {env.environment_type === 'production' && <Badge tone="red">Live site</Badge>}
                  </span>
                  <span className="mt-0.5 block truncate text-xs text-slate-500">{env.base_url}</span>
                  <span className="mt-0.5 flex items-center gap-1.5 text-xs text-slate-800">
                    <span className={`h-1.5 w-1.5 rounded-full ${env.login ? 'bg-emerald-600' : 'bg-slate-300'}`} aria-hidden="true" />
                    {env.login ? LOGIN[env.login] : 'No login'}
                  </span>
                </span>
                <ChevronRight className={`h-4 w-4 shrink-0 text-slate-500 transition-transform ${open ? 'rotate-90' : ''}`} aria-hidden="true" />
              </button>
              {open && (
                <div className="space-y-6 border-t border-slate-100 p-4">
                  <EnvironmentForm key={JSON.stringify(env)} environment={env} saving={busy} onSave={(payload) => void save(env, payload)} />
                  {env.is_default ? (
                    <div>
                      <h3 className="text-sm font-medium text-slate-900">Logins</h3>
                      <p className="mb-4 mt-0.5 text-xs text-slate-500">Saved encrypted. Passwords are never shown again and never sent to the AI.</p>
                      <ProjectLogins project={project} modules={['frontend', 'backend']} onProjectUpdated={onProject} onProfilesChanged={() => void load()} />
                    </div>
                  ) : (
                    <div className="flex flex-wrap items-center gap-2 border-t border-slate-100 pt-4">
                      <p className="min-w-0 flex-1 basis-56 text-xs text-slate-500">Tests and explorations run on the default environment. Its logins are added when it is the default.</p>
                      <Button size="sm" variant="danger-quiet" onClick={() => setAsking({ what: 'delete', env })}>
                        Delete
                      </Button>
                      <Button size="sm" variant="secondary" onClick={() => setAsking({ what: 'default', env })}>
                        Make Default
                      </Button>
                    </div>
                  )}
                </div>
              )}
            </li>
          );
        })}
      </ul>
      <Modal open={adding} onClose={() => setAdding(false)} title="Add Environment" description="Another address of the same website, such as staging next to live.">
        <EnvironmentForm environment={null} saving={busy} onSave={(payload) => void act(() => addEnvironment(project.id, payload), `${payload.name} added`).then((ok) => ok && setAdding(false))} />
      </Modal>
      <ConfirmDialog
        open={asking !== null}
        onClose={() => setAsking(null)}
        loading={busy}
        danger={asking?.what === 'delete'}
        onConfirm={() => {
          const id = asking?.env.id;
          if (!asking || !id) return;
          if (asking.what === 'delete') void act(() => deleteEnvironment(project.id, id), `${asking.env.name} deleted`);
          else void act(async () => onProject(await makeDefaultEnvironment(project.id, id)), `Everything now runs on ${asking.env.name}`);
        }}
        title={asking?.what === 'delete' ? `Delete ${asking.env.name}?` : `Run everything on ${asking?.env.name ?? ''}?`}
        message={
          asking?.what === 'delete'
            ? 'Its address and its saved logins are deleted. Tests and past runs stay.'
            : `Tests, explorations, schedules and runs from GitHub use ${asking?.env.base_url ?? ''} from now on.${asking?.env.environment_type === 'production' ? ' It is the live site, so tests that change data do not run there.' : ''} You can switch back at any time.`
        }
        confirmLabel={asking?.what === 'delete' ? 'Delete' : 'Make Default'}
      />
    </SettingsPage>
  );
}
