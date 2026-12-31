import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { Link, useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { ArrowDown, FileCode2, FileText, KeyRound, Loader2, Plus, Trash2 } from 'lucide-react';
import {
  answerAccount,
  applyPlan,
  attachCode,
  attachDocument,
  createSessionProject,
  switchSessionModel,
  deleteSession,
  getSession,
  leavePlan,
  leaveReadyRun,
  loginAdded,
  lookAtFailures,
  sendMessage,
  startReadyRun,
  stopAnswer,
  sessionsChanged,
  takeHeldFiles,
  type ChatSession,
  type ProjectDraft,
} from '../api/chatApi';
import { ApiClientError } from '../api/client';
import { cancelJob } from '../api/jobsApi';
import { getProject, type Project } from '../api/projects';
import { ModelMenu, ModelPicker } from '../components/settings/ModelPicker';
import { listProjectTestCases, type TestCaseRecord } from '../api/testGeneration';
import { AccountForm } from '../components/chat/AccountForm';
import { AttachCodeDialog } from '../components/chat/AttachCodeDialog';
import { ChatThread } from '../components/chat/ChatThread';
import { Composer } from '../components/chat/Composer';
import { chatColumnClass, DetailsPanel, ShowDetails, TAB_NAMES, type DetailsTab, type PanelView } from '../components/chat/DetailsPanel';
import { ExplorationPanel } from '../components/chat/ExplorationPanel';
import { ExtraTab } from '../components/chat/ExtraTabs';
import { focusMessage } from '../components/chat/focusMessage';
import { PanelBar } from '../components/chat/PanelBar';
import { usePanel } from '../components/chat/usePanel';
import { DOCUMENT_TYPES, pickFile } from '../components/chat/pickFile';
import { PlanPanel } from '../components/chat/PlanPanel';
import { ProjectLine } from '../components/chat/ProjectLine';
import { ReadyRunCard } from '../components/chat/ReadyRunCard';
import { RunningBar } from '../components/chat/RunningBar';
import { RunPanel } from '../components/chat/RunPanel';
import { SetupPanel } from '../components/chat/SetupPanel';
import { Splitter } from '../components/chat/Splitter';
import { useChatWidth } from '../components/chat/useChatWidth';
import { useProjectOverview } from '../components/chat/useProjectOverview';
import { MenuButton } from '../components/layout/MenuButton';
import { plainTitle } from '../components/testing/grouping';
import { Button, ConfirmDialog, EmptyState, LoadingState, Notice } from '../components/ui';
import { useBackgroundJobs } from '../context/BackgroundJobsContext';

/** The side of the page that belongs to what is happening now. */
function fittingTab(session: ChatSession): DetailsTab {
  const active = session.jobs.filter((j) => j.status === 'queued' || j.status === 'running');
  if (session.waiting_for === 'setup' || session.waiting_for === 'account') return 'setup';
  if (active.some((j) => j.job_type.endsWith('_execution'))) return 'run';
  if (active.some((j) => j.job_type === 'website_crawl')) return 'exploration';
  if (active.some((j) => j.job_type.endsWith('_generation')) || session.waiting_for === 'plan') return 'plan';
  if (session.run_ids.length > 0) return 'run';
  return session.project_id ? 'plan' : 'setup';
}

function AskCard({ title, text, children }: { title: string; text: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="wt-card mb-3 rounded-2xl border border-slate-200 bg-white px-4 py-3.5 shadow-sm">
      <p className="text-[15px] font-medium text-slate-900">{title}</p>
      <p className="mt-0.5 text-xs text-slate-500">{text}</p>
      <div className="mt-3 flex flex-wrap justify-end gap-2">{children}</div>
    </section>
  );
}

const testTitle = (tests: TestCaseRecord[], id: number | null) => {
  const test = tests.find((t) => t.id === id);
  return test && plainTitle(test.title);
};

export function ChatPage() {
  const id = Number(useParams().sessionId);
  // A new conversation starts with empty fields, so nothing typed goes to the wrong one.
  return <Conversation key={id} id={id} />;
}

function Conversation({ id }: { id: number }) {
  const navigate = useNavigate();
  const { refreshActiveJobs } = useBackgroundJobs();
  const [session, setSession] = useState<ChatSession | null>(null);
  const [missing, setMissing] = useState(false);
  const [offline, setOffline] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [text, setText] = useState('');
  const [pending, setPending] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState<ProjectDraft | null>(null);
  const [showMissing, setShowMissing] = useState(false);
  const [project, setProject] = useState<Project | null>(null);
  const [tests, setTests] = useState<TestCaseRecord[]>([]);
  const panel = usePanel();
  const { tab, go } = panel;
  const [view, setView] = useState<PanelView>('both');
  const width = useChatWidth();
  // Shown while the end of the conversation is out of view.
  const thread = useRef<HTMLDivElement>(null);
  const [away, setAway] = useState(false);
  // On a small screen either the conversation or the side panel is in view.
  const [panelInView, setPanelInView] = useState(false);
  const [steps, setSteps] = useState<Record<number, string[]>>({});
  const [codeFile, setCodeFile] = useState<File | null>(null);
  const [codeOpen, setCodeOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [accountOpen, setAccountOpen] = useState(false);

  // An answer that was asked for earlier must not replace a newer one.
  const asked = useRef(0);
  const summary = useRef('');
  const draftKey = useRef('');

  const show = useCallback((next: ChatSession) => {
    setSession(next);
    setOffline(false);
    setSteps((prev) => {
      let changed = prev;
      for (const job of next.jobs) {
        const step = job.current_step;
        const seen = changed[job.id] ?? [];
        if (step && seen[seen.length - 1] !== step) changed = { ...changed, [job.id]: [...seen, step].slice(-20) };
      }
      return changed;
    });
    // The user may be editing the draft: only a new proposal replaces it.
    const nextDraft = JSON.stringify(next.draft);
    if (nextDraft !== draftKey.current) {
      draftKey.current = nextDraft;
      setDraft(next.draft);
    }
    const nextSummary = `${next.status}|${next.project_id}|${next.title}`;
    if (summary.current && summary.current !== nextSummary) sessionsChanged();
    summary.current = nextSummary;
  }, []);

  const refresh = useCallback(async () => {
    const mine = ++asked.current;
    try {
      const next = await getSession(id);
      if (mine === asked.current) show(next);
    } catch (err) {
      if (mine !== asked.current) return;
      if (err instanceof ApiClientError && err.status === 404) setMissing(true);
      else setOffline(true);
    }
  }, [id, show]);

  /** Sends something the user did. The answer is the whole conversation. */
  const act = useCallback(
    async (work: () => Promise<ChatSession>): Promise<boolean> => {
      setBusy(true);
      setError(null);
      asked.current++;
      try {
        const next = await work();
        asked.current++;
        show(next);
        return true;
      } catch (err) {
        setError(err instanceof Error ? err.message : 'That did not work.');
        return false;
      } finally {
        setBusy(false);
      }
    },
    [show],
  );

  useEffect(() => {
    void (async () => {
      const files = takeHeldFiles(id);
      await refresh();
      if (files?.code) setCodeFile(files.code);
      for (const document of files?.documents ?? []) await act(() => attachDocument(id, document));
    })();
  }, [id, refresh, act]);

  // Ask again while something is going on. After a lost connection too, until it is back.
  const working = session?.status === 'working';
  useEffect(() => {
    if (missing || (!working && !offline)) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState !== 'hidden') void refresh();
    }, offline ? 5000 : 2000);
    return () => window.clearInterval(timer);
  }, [working, offline, missing, refresh]);
  useEffect(() => {
    // Work also ends while the tab is in the background; catch up on return.
    const onVisible = () => {
      if (document.visibilityState !== 'hidden') void refresh();
    };
    document.addEventListener('visibilitychange', onVisible);
    return () => document.removeEventListener('visibilitychange', onVisible);
  }, [refresh]);
  // The other pages follow the jobs that were started here.
  useEffect(() => () => void refreshActiveJobs(), [refreshActiveJobs]);

  const fitting = session ? fittingTab(session) : 'setup';
  useEffect(() => go(fitting), [fitting, go]);
  // The sidebar opens a tab next to the conversation. Once it is loaded, or the fitting tab would cover it.
  const askedTab = useSearchParams()[0].get('tab') as DetailsTab | null;
  const { key: visit } = useLocation();
  const loaded = session !== null;
  useEffect(() => {
    if (!loaded || !askedTab || !TAB_NAMES.includes(askedTab)) return;
    go(askedTab);
    setPanelInView(true);
    setView((v) => (v === 'hidden' ? 'both' : v));
    // `visit` changes when the same link is followed again.
  }, [loaded, askedTab, visit, go]);

  const projectId = session?.project_id ?? null;
  const { overview } = useProjectOverview(projectId, `${session?.status}|${session?.documents.length}`);
  const proposedKey = session?.proposed_ids.join(',') ?? '';
  useEffect(() => {
    if (!projectId) return;
    let left = false;
    getProject(projectId)
      .then((p) => !left && setProject(p))
      .catch(() => undefined); // The conversation itself says what is wrong.
    return () => {
      left = true;
    };
  }, [projectId]);
  useEffect(() => {
    if (!projectId) return;
    let left = false;
    listProjectTestCases(projectId)
      .then((t) => !left && setTests(t))
      .catch((err) => !left && setError(err instanceof Error ? err.message : 'The tests could not be loaded.'));
    return () => {
      left = true;
    };
  }, [projectId, proposedKey, working]);

  // Code chosen before the project existed: now it can be sent, after the question about the AI.
  useEffect(() => {
    if (projectId && codeFile) setCodeOpen(true);
  }, [projectId, codeFile]);

  if (missing) {
    return (
      <main className="p-8">
        <EmptyState title="This conversation does not exist" description="It may have been deleted." action={<Button onClick={() => navigate('/')}>Start a New One</Button>} />
      </main>
    );
  }
  if (!session) {
    return (
      <main className="p-8">
        {offline ? <Notice tone="error">The server does not answer. I keep trying.</Notice> : <LoadingState title="Opening the conversation" />}
      </main>
    );
  }

  const locked = busy || session.thinking;
  const send = async (words: string) => {
    if (locked || !words.trim()) return;
    const typed = words === text;
    if (typed) setText('');
    setPending(words.trim());
    const arrived = await act(() => sendMessage(id, words.trim()));
    setPending(null);
    // A message that did not arrive goes back into the field.
    if (!arrived && typed) setText((now) => now || words);
  };
  const showTab = (next: DetailsTab) => {
    go(next);
    setPanelInView(true);
    setView((v) => (v === 'hidden' ? 'both' : v));
  };
  const showChat = () => {
    setPanelInView(false);
    setView((v) => (v === 'wide' ? 'both' : v));
  };
  const createProject = () => {
    if (!draft) return;
    if (!draft.environment_type) {
      setShowMissing(true);
      showTab('setup');
      return;
    }
    void act(() => createSessionProject(id, draft)).then((ok) => ok && setPanelInView(false));
  };
  const addDocument = () => pickFile(DOCUMENT_TYPES, (file) => void act(() => attachDocument(id, file)));
  const addCode = () => {
    if (projectId) setCodeOpen(true);
    else pickFile('.zip', setCodeFile);
  };

  const running = session.jobs.find((j) => j.job_type.endsWith('_execution') && (j.status === 'running' || j.status === 'queued'));
  const askInChat = (command: string) => {
    showChat();
    void send(command);
  };
  const changeTest = (changed: TestCaseRecord) => setTests((all) => all.map((t) => (t.id === changed.id ? changed : t)));
  const startTests = (ids: number[], confirm: boolean) =>
    void act(() => applyPlan(id, { test_case_ids: ids, run: true, confirm_destructive: confirm })).then((ok) => ok && go('run'));

  const ask =
    session.waiting_for === 'setup' && draft ? (
      <AskCard title={`Ready to create ${draft.name || 'the project'}`} text={draft.environment_type ? draft.base_url : 'Say first whether this is the live site.'}>
        <Button size="sm" variant="secondary" onClick={() => showTab('setup')}>
          Review
        </Button>
        <Button size="sm" loading={busy} onClick={createProject}>
          Create Project
        </Button>
      </AskCard>
    ) : session.waiting_for === 'account' ? (
      <AskCard title="Add a test account" text="So I can test what is behind the login. The password never appears in this conversation.">
        <Button size="sm" variant="secondary" disabled={busy} onClick={() => void act(() => answerAccount(id, false))}>
          Go On Without
        </Button>
        {!accountOpen && (
          <Button size="sm" onClick={() => setAccountOpen(true)}>
            Add Test Account
          </Button>
        )}
        {accountOpen && project && (
          <div className="max-h-[45vh] w-full overflow-y-auto border-t border-slate-100 pt-3 text-sm">
            <AccountForm project={project} onSaved={() => void act(() => answerAccount(id, true)).then(sessionsChanged)} />
          </div>
        )}
      </AskCard>
    ) : session.waiting_for === 'plan' ? (
      <AskCard title={`${session.proposed_ids.length} new test${session.proposed_ids.length === 1 ? '' : 's'} ready`} text="Choose which of them run now.">
        <Button size="sm" variant="secondary" disabled={busy} onClick={() => void act(() => leavePlan(id))}>
          Not Now
        </Button>
        <Button size="sm" onClick={() => showTab('plan')}>
          Review Plan
        </Button>
      </AskCard>
    ) : session.waiting_for === 'run' ? (
      <ReadyRunCard
        ids={session.ready_ids ?? []}
        tests={tests}
        project={project}
        overview={overview}
        busy={busy}
        onRun={() => void act(() => startReadyRun(id))}
        onLeave={() => void act(() => leaveReadyRun(id))}
      />
    ) : session.failed_count > 0 && !working ? (
      <AskCard title={`${session.failed_count} test${session.failed_count === 1 ? '' : 's'} did not pass`} text="I can judge each one: is the website wrong, or the test?">
        <Button size="sm" variant="secondary" onClick={() => showTab('run')}>
          View Run
        </Button>
        <Button size="sm" disabled={busy} onClick={() => void act(() => lookAtFailures(id))}>
          Look at the Failures
        </Button>
      </AskCard>
    ) : null;

  return (
    <main className="flex h-dvh min-h-0">
      <section
        aria-label="Chat"
        className={chatColumnClass(view, panelInView)}
        style={width.style}
      >
        <header className="flex h-14 shrink-0 items-center gap-2 border-b border-slate-200 px-4">
          <MenuButton className="-ml-2" />
          <h1 className="min-w-0 flex-1 truncate text-sm font-medium text-slate-900">{session.title}</h1>
          <span className="flex shrink-0 items-center gap-1.5 text-xs text-slate-500" role="status">
            {working && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            {session.activity ?? (working ? 'Working' : session.status === 'waiting' ? 'Waiting for you' : 'Ready')}
          </span>
          <button
            type="button"
            aria-label="Delete conversation"
            title="Delete conversation"
            onClick={() => setDeleting(true)}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
          >
            <Trash2 className="h-4 w-4" />
          </button>
          <Link
            to={projectId ? `/?project=${projectId}` : '/'}
            aria-label="Start a new session"
            className="flex shrink-0 items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100"
          >
            <Plus className="h-3.5 w-3.5" aria-hidden="true" />
            New
          </Link>
          <ShowDetails view={view} onShow={() => setView('both')} onOpen={() => setPanelInView(true)} />
        </header>

        <div
          ref={thread}
          onScroll={(e) => {
            const box = e.currentTarget;
            setAway(box.scrollHeight - box.scrollTop - box.clientHeight > 240);
          }}
          className="min-h-0 flex-1 overflow-y-auto"
        >
          <ChatThread
            session={session}
            steps={steps}
            busy={locked}
            pending={pending}
            onSend={(words) => void send(words)}
            onShow={showTab}
            screens={{
              project,
              overview,
              onShow: showTab,
              onLogin: () => void act(() => loginAdded(id)).then(sessionsChanged),
              onAttachCode: addCode,
              onAttachDocument: addDocument,
            }}
            onStop={(jobId) =>
              void act(async () => {
                await cancelJob(jobId);
                return getSession(id);
              })
            }
          />
        </div>

        <div className="relative shrink-0 px-4 pb-3">
          {away && (
            <button
              type="button"
              onClick={() => thread.current?.scrollTo?.({ top: thread.current.scrollHeight, behavior: 'smooth' })}
              className="absolute bottom-full left-1/2 mb-2 flex -translate-x-1/2 items-center gap-1.5 whitespace-nowrap rounded-full border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 shadow-md hover:bg-slate-50"
            >
              <ArrowDown className="h-3.5 w-3.5" aria-hidden="true" />
              Back to Latest
            </button>
          )}
          {offline && (
            <Notice tone="warning" className="mb-3">
              The server does not answer. I keep trying.
            </Notice>
          )}
          {error && (
            <Notice tone="error" className="mb-3">
              {error}
            </Notice>
          )}
          {running && <RunningBar job={running} onWatch={() => showTab('run')} />}
          {ask}
          <Composer
            value={text}
            onChange={setText}
            onSend={() => void send(text)}
            busy={locked}
            onStop={session.thinking ? () => void act(() => stopAnswer(id)) : undefined}
            autoFocus
            commands={Boolean(projectId)}
            tools={
              project ? (
                <ModelPicker project={project} onProject={setProject} compact />
              ) : (
                !projectId && <ModelMenu value={session.ai_model ?? null} saving={busy} onChange={(model) => void act(() => switchSessionModel(id, model))} compact />
              )
            }
            placeholder={projectId ? 'Ask about a result, a failure, or what to test next' : "Paste your website's address, or say what to test"}
            menu={[
              { label: 'Attach requirements (txt, md, docx)', icon: <FileText className="h-4 w-4" />, onSelect: addDocument },
              { label: 'Attach code (ZIP)', icon: <FileCode2 className="h-4 w-4" />, onSelect: addCode },
              ...(projectId
                ? [{ label: 'Test accounts', icon: <KeyRound className="h-4 w-4" />, onSelect: () => showTab('setup') }]
                : []),
            ]}
            files={!projectId && codeFile ? [{ name: `${codeFile.name} (after the project is created)`, onRemove: () => setCodeFile(null) }] : []}
          />
          {project && <ProjectLine name={project.name} overview={overview} />}
        </div>
      </section>

      {view === 'both' && <Splitter percent={width.percent} onChange={width.change} />}
      <DetailsPanel
        tab={tab}
        testTitle={testTitle(tests, panel.lastTestId)}
        onTab={go}
        bar={projectId ? <PanelBar panel={panel} test={tests.find((t) => t.id === panel.testId)} projectId={projectId} project={project} overview={overview} /> : undefined}
        newTests={session.proposed_ids.length}
        projectId={projectId}
        overview={overview}
        view={view}
        onView={setView}
        inView={panelInView}
        onBack={() => setPanelInView(false)}
      >
            {tab === 'setup' && (
              <>
                <SetupPanel
                  project={project}
                  overview={overview}
                  mustAddAccount={session.waiting_for === 'account'}
                  draft={draft}
                  onDraft={setDraft}
                  showMissing={showMissing}
                  onAccountSaved={() => {
                    if (session.waiting_for === 'account') void act(() => answerAccount(id, true));
                  }}
                  onAttachCode={addCode}
                  onAttachDocument={addDocument}
                />
                {session.waiting_for === 'setup' && draft && (
                  <div className="mt-4 flex justify-end">
                    <Button loading={busy} onClick={createProject}>
                      Create Project
                    </Button>
                  </div>
                )}
              </>
            )}
            {tab === 'exploration' && <ExplorationPanel session={session} project={project} lastJobId={overview?.crawl_job_id} busy={locked || working} onAsk={askInChat} onAttachCode={addCode} />}
            {tab === 'plan' && (
              <PlanPanel
                session={session}
                project={project}
                tests={tests}
                login={overview?.login}
                busy={locked || working}
                onApply={(ids, run, confirm) =>
                  void act(() => applyPlan(id, { test_case_ids: ids, run, confirm_destructive: confirm }))
                }
                onPlan={() => void send('/plan')}
                onEdit={() => showTab('tests')}
              />
            )}
            {tab === 'run' && (
              <RunPanel session={session} project={project} overview={overview} tests={tests} busy={locked || working} onRun={startTests} onAsk={askInChat} onTest={changeTest} onSettings={() => go('behavior')} onOpenTest={(runId, testId) => go('test', runId, testId)} onShowTests={() => go('tests')} />
            )}
            <ExtraTab
              panel={panel}
              session={session}
              project={project}
              onProject={setProject}
              overview={overview}
              tests={tests}
              busy={locked || working}
              onRun={startTests}
              onAsk={askInChat}
              onWrite={(words) => {
                setText((typed) => (typed.startsWith(words) ? typed : words + typed));
                showChat();
                focusMessage();
              }}
              onAttachCode={addCode}
              onAttachDocument={addDocument}
              onTest={changeTest}
            />
      </DetailsPanel>

      {codeOpen && projectId && (
        <AttachCodeDialog
          projectId={projectId}
          firstFile={codeFile}
          onClose={() => {
            setCodeOpen(false);
            setCodeFile(null);
          }}
          onAttach={async (code) => {
            show(await attachCode(id, code));
          }}
        />
      )}
      <ConfirmDialog
        open={deleting}
        onClose={() => setDeleting(false)}
        onConfirm={() => {
          void deleteSession(id)
            .then(() => {
              sessionsChanged();
              navigate(projectId ? `/?project=${projectId}` : '/');
            })
            .catch((err) => {
              setDeleting(false);
              setError(err instanceof Error ? err.message : 'The conversation could not be deleted.');
            });
        }}
        danger
        title="Delete this conversation?"
        message="Only the conversation is deleted. The project, its tests and its results stay."
        confirmLabel="Delete"
      />
    </main>
  );
}
