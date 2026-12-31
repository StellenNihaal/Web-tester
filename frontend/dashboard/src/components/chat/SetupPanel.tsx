import { useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { ChevronDown, ChevronRight, FileCode2, FileText, Info } from 'lucide-react';
import { sessionsChanged, type ProjectDraft } from '../../api/chatApi';
import type { LoginState, ProjectOutput, ProjectOverview } from '../../api/projectHomeApi';
import type { Project } from '../../api/projects';
import { formatDateTime, timeAgo } from '../dateTime';
import { statusLabel } from '../testing/grouping';
import { testingPath } from '../testing/testingPaths';
import { Badge, Button, ChoiceTabs } from '../ui';
import { AccountForm } from './AccountForm';
import { DraftForm } from './DraftForm';
import { fileSize } from './fileSize';
import { LoginHelp } from './LoginHelp';
import { DeleteButton } from './SourceParts';
import { useLogin } from './useLogin';
import { useSourceFiles } from './useSourceFiles';

function Section({ title, count, link, children }: { title: string; count?: number; link?: ReactNode; children: ReactNode }) {
  const [open, setOpen] = useState(true);
  return (
    <section aria-label={title} className="border-b border-slate-200 py-4 last:border-b-0">
      <div className="mb-1 flex items-center justify-between gap-3">
        <h3>
          <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="flex items-center gap-2 text-[15px] font-medium text-slate-900">
            {title}
            {count !== undefined && <span className="text-sm font-normal text-slate-500">{count}</span>}
            {open ? <ChevronDown className="h-4 w-4 text-slate-500" /> : <ChevronRight className="h-4 w-4 text-slate-500" />}
          </button>
        </h3>
        {link}
      </div>
      {open && children}
    </section>
  );
}

const quietLink = 'text-sm text-slate-500 hover:text-slate-900 hover:underline';

export function projectType(project: Project, overview: ProjectOverview | null): string {
  const api = Boolean(project.api_base_url) || (overview?.endpoints ?? 0) > 0;
  return api ? 'Website and API' : 'Website';
}

// --- Environment and login -----------------------------------------------------------------------

function loginText(login: LoginState | null): { dot: string; text: string } {
  if (!login) return { dot: 'bg-slate-300', text: 'No login · only public pages are tested' };
  if (login.state === 'failed') return { dot: 'bg-amber-500', text: `${login.name} · the login did not work` };
  if (login.state === 'ok') return { dot: 'bg-emerald-500', text: `${login.name} · logged in${login.checked_at ? ` ${timeAgo(login.checked_at)}` : ''}` };
  return { dot: 'bg-slate-400', text: `${login.name} · not tried yet` };
}

function Environment({ project, login, mustAdd, onAccountSaved }: { project: Project; login: LoginState | null; mustAdd: boolean; onAccountSaved: () => void }) {
  const [open, setOpen] = useState(false);
  const attempt = useLogin(project.id, login);
  const { working, logIn, openBrowser } = attempt;
  const saved = () => {
    setAdding(false);
    onAccountSaved();
  };
  const [adding, setAdding] = useState(false);
  const showForm = mustAdd || adding;
  const { dot, text } = loginText(login);

  return (
    <div className="wt-card mt-2 rounded-xl border border-slate-200 bg-white">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3">
        <div className="min-w-0 flex-1 basis-56">
          <p className="flex items-center gap-2 text-sm">
            <span className="font-medium text-slate-900">{project.environment_name ?? 'default'}</span>
            <Badge tone={project.environment_type === 'production' ? 'red' : 'neutral'}>{statusLabel(project.environment_type)}</Badge>
          </p>
          <p className="mt-0.5 truncate text-xs text-slate-500" title={project.base_url}>
            {project.base_url}
          </p>
        </div>
        <p className="flex min-w-0 items-center gap-2 text-xs text-slate-600">
          <span className={`h-2 w-2 shrink-0 rounded-full ${dot}`} aria-hidden="true" />
          {text}
        </p>
        {!showForm &&
          (login ? (
            login.state !== 'ok' && (
              <Button size="sm" variant="secondary" loading={working} onClick={() => (login.state === 'failed' ? openBrowser() : void logIn())}>
                {login.state === 'failed' ? 'Log In Again' : 'Log In'}
              </Button>
            )
          ) : (
            <Button size="sm" variant="secondary" onClick={() => setAdding(true)}>
              Add Login
            </Button>
          ))}
        <button
          type="button"
          aria-label="Environment details"
          aria-expanded={open || showForm}
          onClick={() => setOpen(!open)}
          className="rounded-lg p-1 text-slate-500 hover:bg-slate-100"
        >
          {open || showForm ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
        </button>
      </div>

      <LoginHelp project={project} login={login} attempt={attempt} onSaved={saved} className="px-4 pb-3" />

      {(open || showForm) && (
        <div className="space-y-4 border-t border-slate-100 px-4 py-4 text-sm">
          {showForm ? (
            <>
              <AccountForm
                key={project.id}
                project={project}
                onSaved={() => {
                  sessionsChanged();
                  saved();
                }}
              />
              {!login && (
                <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-4">
                  <p className="min-w-0 flex-1 basis-56 text-slate-600">Google, a one-time code or a CAPTCHA? Log in yourself; only the finished login is kept.</p>
                  <Button size="sm" variant="secondary" onClick={openBrowser}>
                    Open Live Browser
                  </Button>
                </div>
              )}
            </>
          ) : (
            <>
              {login?.state === 'failed' && login.message && <p className="text-slate-600">{login.message}</p>}
              <p className="text-slate-500">
                {project.environment_type === 'production'
                  ? 'This is the live site: tests that change data never run here.'
                  : 'Tests that change data run here only after you confirm them.'}
              </p>
              <div className="flex flex-wrap gap-2">
                {login && (
                  <>
                    <Button size="sm" variant="secondary" loading={working} onClick={() => void logIn()}>
                      Check the Login
                    </Button>
                    <Button size="sm" variant="secondary" disabled={working} onClick={openBrowser}>
                      Open Live Browser
                    </Button>
                  </>
                )}
                <Button size="sm" variant="secondary" onClick={() => setAdding(true)}>
                  {login ? 'Add Another Login' : 'Add Login'}
                </Button>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  );
}

// --- Context -------------------------------------------------------------------------------------

function ContextRow({ icon, title, action, children }: { icon: ReactNode; title: string; action: ReactNode; children: ReactNode }) {
  return (
    <div className="flex items-start gap-3 px-4 py-3.5">
      <span className="mt-0.5 text-slate-500">{icon}</span>
      <div className="min-w-0 flex-1 text-sm">
        <p className="font-medium text-slate-900">{title}</p>
        {children}
      </div>
      {action}
    </div>
  );
}

const box = 'wt-card mt-3 divide-y divide-slate-100 overflow-hidden rounded-xl border border-slate-200 bg-white';

function outputLink(output: ProjectOutput, projectId: number): string {
  if (output.kind === 'report') return testingPath(output.module ?? 'frontend', 'reports', { projectId, id: output.id });
  return `/${output.kind === 'code' ? 'code-analysis' : 'seo-testing'}?project=${projectId}`;
}

type ContextTab = 'sources' | 'files' | 'outputs';

/** What the agent reads (code and documents), the files for upload tests, and what came out so far. */
export function Context({ project, overview, onAttachCode, onAttachDocument }: { project: Project; overview: ProjectOverview | null; onAttachCode: () => void; onAttachDocument: () => void }) {
  const [tab, setTab] = useState<ContextTab>('sources');
  const sourceFiles = useSourceFiles(project.id);
  const documents = (overview?.documents ?? []).filter((d) => d.kind === 'requirement');
  const files = overview?.test_files ?? [];
  const outputs = overview?.outputs ?? [];

  return (
    <>
      <div className="mt-2">
        <ChoiceTabs<ContextTab>
          label="Context"
          value={tab}
          onChange={setTab}
          options={[
            { value: 'sources', label: `Sources ${sourceCount(overview)} of 2` },
            { value: 'files', label: `Test Files ${files.length}` },
            { value: 'outputs', label: `Outputs ${outputs.length}` },
          ]}
        />
      </div>

      {tab === 'sources' && (
        <>
          <div className={box}>
            <ContextRow
              icon={<FileCode2 className="h-4 w-4" />}
              title="Code"
              action={
                <Button size="sm" variant="secondary" onClick={onAttachCode}>
                  {overview?.code_source ? 'Update' : 'Add'}
                </Button>
              }
            >
              {overview?.code_source ? (
                <Link className="break-all text-blue-700 hover:underline" to={`/code-analysis?project=${project.id}`}>
                  {overview.code_source}
                </Link>
              ) : (
                <p className="text-slate-500">None yet. Give me a GitHub repository, like github.com/you/app, or a ZIP file.</p>
              )}
            </ContextRow>
            <ContextRow
              icon={<FileText className="h-4 w-4" />}
              title="Docs"
              action={
                <Button size="sm" variant="secondary" onClick={onAttachDocument}>
                  Attach
                </Button>
              }
            >
              {documents.length === 0 ? (
                <p className="text-slate-500">None yet. Attach requirements or specs, so tests check what the product should do.</p>
              ) : (
                <ul className="mt-0.5 space-y-0.5">
                  {documents.map((d) => (
                    <li key={d.id} className="flex items-center gap-1.5">
                      <button type="button" onClick={() => sourceFiles.read(d)} className="min-w-0 truncate text-left text-blue-700 hover:underline">
                        {d.name}
                      </button>
                      {d.cut && <span className="shrink-0 text-xs text-slate-500">(first part)</span>}
                      <DeleteButton name={d.name} onClick={() => sourceFiles.deleteDocument(d)} />
                    </li>
                  ))}
                </ul>
              )}
            </ContextRow>
          </div>
        </>
      )}

      {tab === 'files' && (
        <div className={box}>
          <ContextRow
            icon={<FileText className="h-4 w-4" />}
            title="Files for upload tests"
            action={
              <Button size="sm" variant="secondary" loading={sourceFiles.busy} onClick={sourceFiles.addTestFile}>
                Add
              </Button>
            }
          >
            <p className="text-slate-500">
              {files.length === 0 ? 'None yet. ' : ''}Tests can upload these to the website, for example a photo for a profile.
            </p>
            <ul className="mt-1 space-y-0.5">
              {files.map((f) => (
                <li key={f.name} className="flex items-center gap-1.5 text-slate-700">
                  <span className="min-w-0 truncate">{f.name}</span>
                  <span className="shrink-0 text-xs text-slate-500">{fileSize(f.size_bytes)}</span>
                  <DeleteButton name={f.name} onClick={() => sourceFiles.deleteTestFile(f.name)} />
                </li>
              ))}
            </ul>
          </ContextRow>
        </div>
      )}

      {tab === 'outputs' &&
        (outputs.length === 0 ? (
          <p className="py-8 text-center text-sm text-slate-500">Nothing yet. The brief of the website and the reports of test runs show here.</p>
        ) : (
          <ul className={box}>
            {outputs.map((o) => {
              const brief = o.kind === 'brief' ? overview?.documents.find((d) => d.id === o.id) : undefined;
              const row = (
                <>
                  <FileText className="h-4 w-4 shrink-0 text-slate-500" />
                  <span className="min-w-0 flex-1 truncate text-slate-900">{o.title}</span>
                  <span className="shrink-0 text-xs text-slate-500" title={formatDateTime(o.created_at)}>
                    {timeAgo(o.created_at)}
                  </span>
                </>
              );
              const look = 'flex w-full items-center gap-3 px-4 py-3 text-left text-sm hover:bg-slate-50';
              return (
                <li key={`${o.kind}-${o.id}`}>
                  {brief ? (
                    <button type="button" className={look} onClick={() => sourceFiles.read(brief)}>
                      {row}
                    </button>
                  ) : (
                    <Link className={look} to={outputLink(o, project.id)}>
                      {row}
                    </Link>
                  )}
                </li>
              );
            })}
          </ul>
        ))}

      {sourceFiles.windows}
    </>
  );
}

export function sourceCount(overview: ProjectOverview | null): number {
  return Number(Boolean(overview?.code_source)) + Number(Boolean(overview?.documents.some((d) => d.kind === 'requirement')));
}

// --- The panel -----------------------------------------------------------------------------------

export interface SetupPanelProps {
  project: Project | null;
  overview: ProjectOverview | null;
  draft?: ProjectDraft | null;
  onDraft?: (draft: ProjectDraft) => void;
  showMissing?: boolean;
  /** The conversation waits for a login. */
  mustAddAccount?: boolean;
  onAccountSaved?: () => void;
  onAttachCode: () => void;
  onAttachDocument: () => void;
}

export function SetupPanel({ project, overview, draft = null, onDraft, showMissing = false, mustAddAccount = false, onAccountSaved, onAttachCode, onAttachDocument }: SetupPanelProps) {
  if (!project) {
    return draft && onDraft ? (
      <div className="pt-5">
        <DraftForm draft={draft} onChange={onDraft} showMissing={showMissing} />
      </div>
    ) : (
      <p className="py-16 text-center text-sm text-slate-500">The project shows here as soon as I know the address of the website.</p>
    );
  }
  const manage = (
    <Link to={`/projects/${project.id}`} className={quietLink}>
      Manage
    </Link>
  );
  return (
    <div>
      <p className="-mx-5 flex items-center gap-1.5 border-b border-slate-200 px-5 py-3 text-sm text-slate-600">
        1 environment · {sourceCount(overview)} of 2 sources
        <span title="The code and your documents. The more I know, the better the tests." role="img" aria-label="Sources are the code and your documents. The more I know, the better the tests.">
          <Info className="h-3.5 w-3.5 text-slate-400" />
        </span>
      </p>
      <Section title="Properties" link={manage}>
        <dl className="mt-2 grid grid-cols-[7rem_1fr] gap-x-3 gap-y-2.5 text-sm">
          <dt className="text-slate-500">Name</dt>
          <dd className="break-words text-slate-900">{project.name}</dd>
          <dt className="text-slate-500">Type</dt>
          <dd className="text-slate-900">{projectType(project, overview)}</dd>
          {project.api_base_url && (
            <>
              <dt className="text-slate-500">API address</dt>
              <dd className="break-all text-slate-900">{project.api_base_url}</dd>
            </>
          )}
        </dl>
      </Section>
      <Section title="Environments" count={1} link={manage}>
        <Environment project={project} login={overview?.login ?? null} mustAdd={mustAddAccount} onAccountSaved={() => onAccountSaved?.()} />
      </Section>
      <Section
        title="Context"
        link={
          <Link to={`/sources?project=${project.id}`} className={quietLink}>
            Manage Sources
          </Link>
        }
      >
        <Context project={project} overview={overview} onAttachCode={onAttachCode} onAttachDocument={onAttachDocument} />
      </Section>
    </div>
  );
}
