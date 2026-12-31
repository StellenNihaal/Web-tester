import { useCallback, useEffect, useState, type ReactNode } from 'react';
import { Check, Copy, KeyRound, ShieldCheck } from 'lucide-react';
import { sessionsChanged } from '../../api/chatApi';
import { createCiKey, deleteCiKey, listCiKeys, type CiKey } from '../../api/ciApi';
import type { ProjectOverview } from '../../api/projectHomeApi';
import type { Project } from '../../api/projects';
import { DeleteButton } from '../chat/SourceParts';
import { copyText } from '../copyText';
import { timeAgo } from '../dateTime';
import { Button, ConfirmDialog, Input, Notice, useToast } from '../ui';
import { Scenery } from './Scenery';
import { SettingsPage } from './SettingsParts';
import { isBranch, isPrivateAddress, workflowFile } from './workflowFile';

function Step({ number, done, active, title, children }: { number: number; done: boolean; active: boolean; title: string; children: ReactNode }) {
  return (
    <li className="relative flex gap-3 pb-3 last:pb-0">
      <span
        className={`relative z-10 flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-xs font-medium ${done ? 'bg-emerald-600 text-white' : active ? 'bg-slate-900 text-white' : 'bg-slate-200 text-slate-700'}`}
      >
        {done ? <Check className="h-4 w-4" aria-label="Done" /> : number}
      </span>
      {number === 1 && <span className="absolute bottom-0 left-4 top-8 w-px bg-slate-200" aria-hidden="true" />}
      <section aria-label={title} className={`wt-card min-w-0 flex-1 space-y-4 rounded-xl border bg-white p-5 ${active && !done ? 'border-emerald-500' : 'border-slate-200'}`}>
        <h4 className="text-sm font-medium text-slate-900">{title}</h4>
        {children}
      </section>
    </li>
  );
}

/** The comment under a pull request, with the newest results of this project. The words are those of the backend. */
function CommentPreview({ overview }: { overview: ProjectOverview | null }) {
  const { passed, failed, blocked } = overview?.last_results ?? { passed: 0, failed: 0, blocked: 0 };
  const total = passed + failed + blocked;
  const [head, look] =
    total === 0
      ? ['WebTester is running', 'border-slate-400 bg-slate-50']
      : failed > 0
        ? [`WebTester: ${failed} failed`, 'border-red-500 bg-red-50']
        : blocked > 0
          ? [`WebTester ran into trouble: ${blocked} blocked`, 'border-amber-500 bg-amber-50']
          : ['WebTester: everything passed', 'border-emerald-600 bg-emerald-50'];
  return (
    <Scenery>
      <div className="flex gap-3">
        <span className="hidden h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-emerald-600 text-white sm:flex" aria-hidden="true">
          <ShieldCheck className="h-5 w-5" />
        </span>
        <div className="min-w-0 flex-1 overflow-hidden rounded-xl border border-slate-200 bg-white text-sm shadow-lg">
          <p className="border-b border-slate-100 px-4 py-2.5 text-slate-600">
            <span className="font-medium text-slate-900">github-actions</span> <span className="rounded-full border border-slate-200 px-1.5 text-xs">bot</span> commented
          </p>
          <div className={`m-4 border-l-2 px-4 py-3 ${look}`}>
            <p className="font-medium text-slate-900">{head}</p>
            <p className="mt-1 text-xs text-slate-700">
              Results: {passed} passed · {failed} failed · {blocked} blocked · {total} total · <span className="underline">View Full Report</span>
            </p>
          </div>
          {failed + blocked > 0 && <p className="px-4 pb-4 text-xs text-slate-700">▸ {failed + blocked} to look at</p>}
        </div>
      </div>
    </Scenery>
  );
}

const code = 'font-mono text-xs text-slate-900';

/** Runs the approved tests from a workflow in the user's repository. */
export function GitHubAction({ project, overview }: { project: Project; overview: ProjectOverview | null }) {
  const { showToast } = useToast();
  const [keys, setKeys] = useState<CiKey[] | null>(null);
  const [fresh, setFresh] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<CiKey | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [onPush, setOnPush] = useState(true);
  const [branch, setBranch] = useState('main');
  const [pullRequests, setPullRequests] = useState(true);
  const origin = window.location.origin;
  const badBranch = onPush && !isBranch(branch.trim());
  const file = workflowFile(origin, { branch: onPush ? branch.trim() : '', pullRequests });
  const hasKey = Boolean(keys?.length);
  const hasRun = Boolean(keys?.some((k) => k.last_used_at));

  const load = useCallback(async () => {
    try {
      setKeys(await listCiKeys(project.id));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The keys could not be loaded.');
    }
  }, [project.id]);
  useEffect(() => {
    setFresh(null);
    void load();
  }, [load]);

  const act = async (work: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await work();
      await load();
      sessionsChanged(); // the bar above says whether GitHub is connected
    } catch (err) {
      setError(err instanceof Error ? err.message : 'That did not work.');
    } finally {
      setBusy(false);
    }
  };
  const copy = async (text: string, what: string) => {
    try {
      await copyText(text);
      showToast({ title: `${what} copied`, variant: 'success' });
    } catch {
      showToast({ title: 'Not copied', message: 'The browser does not allow copying here. Mark the text and copy it by hand.', variant: 'error' });
    }
  };

  return (
    <SettingsPage title="GitHub Action">
      {error && <Notice tone="error">{error}</Notice>}
      {isPrivateAddress(origin) && (
        <Notice tone="warning">
          This app runs at {origin}, an address only your own network can reach. GitHub&apos;s machines cannot. Use a self-hosted runner in this network, as in the file below, or open this
          page at a public address.
        </Notice>
      )}
      {overview?.approved_tests === 0 && <Notice tone="info">No test is approved yet, so a run from GitHub would have nothing to do.</Notice>}

      <div>
        <h3 className="mb-3 text-[15px] font-medium text-slate-900">
          Get started <span className="ml-1 text-xs font-normal text-slate-500">{Number(hasKey) + Number(hasRun)} of 2</span>
        </h3>
        <ol>
          <Step number={1} done={hasKey} active title="Connect your repository">
            <p className="text-xs leading-relaxed text-slate-500">
              There is no app to install: a key lets your repository start the approved tests of this project and read how they ended, nothing else. Make one, then save it on GitHub under Settings,
              Secrets and variables, Actions, New repository secret, with the name <code className={code}>WEBTESTER_KEY</code>.
            </p>
            {fresh && (
              <Notice tone="success">
                <p className="font-medium">Copy the key now. It is not shown again.</p>
                <p className="mt-2 flex flex-wrap items-center gap-2">
                  <code className="min-w-0 break-all rounded bg-white px-2 py-1 font-mono text-xs text-slate-900">{fresh}</code>
                  <Button size="sm" variant="secondary" icon={<Copy className="h-3.5 w-3.5" />} onClick={() => void copy(fresh, 'Key')}>
                    Copy Key
                  </Button>
                </p>
              </Notice>
            )}
            {keys !== null && keys.length > 0 && (
              <ul aria-label="Keys" className="divide-y divide-slate-100 text-sm">
                {keys.map((k) => (
                  <li key={k.id} className="flex flex-wrap items-center gap-x-3 py-2">
                    <span className="font-medium text-slate-900">{k.name}</span>
                    <code className="font-mono text-xs text-slate-500">…{k.hint}</code>
                    <span className="min-w-0 flex-1 text-right text-xs text-slate-500">{k.last_used_at ? `used ${timeAgo(k.last_used_at)}` : 'not used yet'}</span>
                    <DeleteButton name={`the key ending in ${k.hint}`} onClick={() => setDeleting(k)} />
                  </li>
                ))}
              </ul>
            )}
            <Button
              variant={hasKey ? 'secondary' : 'primary'}
              loading={busy}
              icon={<KeyRound className="h-4 w-4" />}
              onClick={() => void act(async () => setFresh((await createCiKey(project.id, 'GitHub Action')).key))}
            >
              {hasKey ? 'Make Another Key' : 'Make a Key'}
            </Button>
          </Step>

          <Step number={2} done={hasRun} active={hasKey} title="Add a trigger">
            <p className="text-xs leading-relaxed text-slate-500">Pick what starts a run. The file below follows your choice; it can always be started by hand on GitHub too.</p>
            <div className="space-y-2.5 text-sm text-slate-900">
              <label className="flex items-center gap-2.5">
                <input type="checkbox" checked={pullRequests} onChange={(e) => setPullRequests(e.target.checked)} />
                Every pull request, with the result as a comment
              </label>
              <div className="flex flex-wrap items-center gap-2.5">
                <label className="flex items-center gap-2.5">
                  <input type="checkbox" checked={onPush} onChange={(e) => setOnPush(e.target.checked)} />
                  A push to the branch
                </label>
                <div className="w-40">
                  <Input aria-label="Branch" disabled={!onPush} value={branch} error={badBranch ? 'Not a branch name' : undefined} onChange={(e) => setBranch(e.target.value)} />
                </div>
              </div>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-xs text-slate-500">
                Save this as <code className={code}>.github/workflows/webtester.yml</code>.
              </p>
              <Button size="sm" variant={hasKey ? 'primary' : 'secondary'} disabled={badBranch} icon={<Copy className="h-3.5 w-3.5" />} onClick={() => void copy(file, 'Workflow')}>
                Copy File
              </Button>
            </div>
            <pre aria-label="Workflow file" tabIndex={0} className="max-h-64 overflow-auto rounded-lg border border-slate-200 bg-slate-50 p-3 font-mono text-xs leading-relaxed text-slate-800">
              {file}
            </pre>
            <p className="text-xs text-slate-500">The tests run against {project.base_url}, so deploy your change there first. Tests that change data are left out.</p>
          </Step>
        </ol>
      </div>

      <div>
        <h3 className="text-[15px] font-medium text-slate-900">What lands on a pull request</h3>
        <p className="mb-3 mt-0.5 text-xs text-slate-500">
          {overview?.last_results ? `With the latest results of ${project.name}. ` : ''}The comment updates in place while the run goes.
        </p>
        <CommentPreview overview={overview} />
      </div>

      <ConfirmDialog
        open={deleting !== null}
        onClose={() => setDeleting(null)}
        onConfirm={() => {
          const key = deleting;
          setDeleting(null);
          if (key) void act(() => deleteCiKey(project.id, key.id));
        }}
        danger
        title="Delete this key?"
        message="Workflows that use it can no longer start tests."
        confirmLabel="Delete"
      />
    </SettingsPage>
  );
}
