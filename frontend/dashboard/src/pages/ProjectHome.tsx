import { useEffect, useState } from 'react';
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { Check, FileCode2, FileText, KeyRound, Layers, Minus, X } from 'lucide-react';
import { applyPlan, attachCode, inNewSession, sendMessage, sessionsChanged } from '../api/chatApi';
import { addProjectDocument, type ProjectOverview } from '../api/projectHomeApi';
import { getProject, type Project } from '../api/projects';
import { listProjectTestCases, type TestCaseRecord } from '../api/testGeneration';
import { AttachCodeDialog } from '../components/chat/AttachCodeDialog';
import { Composer } from '../components/chat/Composer';
import { chatColumnClass, DetailsPanel, ShowDetails, TAB_NAMES, type DetailsTab, type PanelView } from '../components/chat/DetailsPanel';
import { ExplorationPanel } from '../components/chat/ExplorationPanel';
import { ExtraTab } from '../components/chat/ExtraTabs';
import { focusMessage } from '../components/chat/focusMessage';
import { DOCUMENT_TYPES, pickFile } from '../components/chat/pickFile';
import { PanelBar } from '../components/chat/PanelBar';
import { PlanPanel } from '../components/chat/PlanPanel';
import { ProjectLine } from '../components/chat/ProjectLine';
import { RunPanel } from '../components/chat/RunPanel';
import { SetupPanel, sourceCount } from '../components/chat/SetupPanel';
import { Splitter } from '../components/chat/Splitter';
import { Line, Paper, StartCard } from '../components/chat/StartCards';
import { useChatWidth } from '../components/chat/useChatWidth';
import { usePanel } from '../components/chat/usePanel';
import { ModelPicker } from '../components/settings/ModelPicker';
import { useProjectOverview } from '../components/chat/useProjectOverview';
import { timeAgo } from '../components/dateTime';
import { plainTitle } from '../components/testing/grouping';
import { MenuButton } from '../components/layout/MenuButton';
import { Button, EmptyState, Notice, useToast } from '../components/ui';

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

function Counts({ overview }: { overview: ProjectOverview }) {
  const last = overview.last_results;
  if (!last) {
    return <p className="text-sm text-slate-500">{overview.tests > 0 ? `${plural(overview.tests, 'test')}, none has run yet` : 'No tests yet'}</p>;
  }
  return (
    <p className="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-slate-600">
      {(
        [
          ['passed', last.passed, 'bg-emerald-400', Check],
          ['failed', last.failed, 'bg-red-400', X],
          ['blocked', last.blocked, 'bg-amber-400', Minus],
        ] as const
      ).map(([label, value, color, Icon]) => (
        <span key={label} className="flex items-center gap-1.5 tabular-nums">
          <span className={`flex h-4 w-4 items-center justify-center rounded text-slate-900 ${color}`} aria-hidden="true">
            <Icon className="h-3 w-3" />
          </span>
          {value} {label}
        </span>
      ))}
      {last.finished_at && <span className="text-slate-500">{timeAgo(last.finished_at)}</span>}
    </p>
  );
}

/** A project before a conversation is open: what is known on the right, what to do next on the left. */
export function ProjectHome({ projectId }: { projectId: number }) {
  const navigate = useNavigate();
  const { showToast } = useToast();
  const [params] = useSearchParams();
  const asked = params.get('tab') as DetailsTab | null;
  const askedRun = Number(params.get('run')) || null;
  const askedTest = Number(params.get('test')) || null;
  const { key: visit } = useLocation();
  const [project, setProject] = useState<Project | null>(null);
  const [missing, setMissing] = useState<string | null>(null);
  const [tests, setTests] = useState<TestCaseRecord[]>([]);
  const { overview } = useProjectOverview(projectId);
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const panel = usePanel();
  const { tab, go } = panel;
  const [view, setView] = useState<PanelView>('both');
  const width = useChatWidth();
  const [panelInView, setPanelInView] = useState(false);
  const [codeOpen, setCodeOpen] = useState(false);

  useEffect(() => {
    if (!asked || !TAB_NAMES.includes(asked)) return;
    if (asked === 'test' && !(askedRun && askedTest)) return;
    go(asked, asked === 'runs' || asked === 'test' ? askedRun : null, asked === 'test' ? askedTest : null);
    setPanelInView(true);
    // `visit` changes when the same link is followed again.
  }, [asked, askedRun, askedTest, visit, go]);

  useEffect(() => {
    let left = false;
    getProject(projectId)
      .then((p) => !left && setProject(p))
      .catch((err) => !left && setMissing(err instanceof Error ? err.message : 'The project could not be loaded.'));
    listProjectTestCases(projectId)
      .then((t) => !left && setTests(t))
      .catch((err) => !left && setError(err instanceof Error ? err.message : 'The tests could not be loaded.'));
    return () => {
      left = true;
    };
  }, [projectId]);

  /** Everything that is done here happens in a new conversation. */
  const start = async (work: (sessionId: number) => Promise<unknown>) => navigate(`/chat/${await inNewSession(projectId, work)}`);
  const act = async (work: (sessionId: number) => Promise<unknown>) => {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await start(work);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'That did not work.');
      setPanelInView(false);
      setBusy(false);
    }
  };
  const begin = (message: string) => {
    if (message.trim()) void act((id) => sendMessage(id, message.trim()));
  };
  const startTests = (ids: number[], confirm: boolean) => void act((id) => applyPlan(id, { test_case_ids: ids, run: true, confirm_destructive: confirm }));
  const changeTest = (changed: TestCaseRecord) => setTests((all) => all.map((t) => (t.id === changed.id ? changed : t)));
  const write = (words: string) => {
    setText((typed) => (typed.startsWith(words) ? typed : words + typed));
    setPanelInView(false);
    setView((v) => (v === 'wide' ? 'both' : v));
    focusMessage();
  };
  const addDocument = () =>
    pickFile(DOCUMENT_TYPES, (file) => {
      setError(null);
      addProjectDocument(projectId, file)
        .then((d) => {
          showToast({ title: 'Attached', message: `${d.name} is used for every test written from now on.`, variant: 'success' });
          sessionsChanged();
        })
        .catch((err) => setError(err instanceof Error ? err.message : 'The document could not be attached.'));
    });
  const showTab = (next: DetailsTab) => {
    go(next);
    setPanelInView(true);
    setView((v) => (v === 'hidden' ? 'both' : v));
  };

  if (missing) {
    return (
      <main className="p-8">
        <EmptyState title="This project cannot be opened" description={missing} action={<Button onClick={() => navigate('/projects')}>All Projects</Button>} />
      </main>
    );
  }

  const wrong = overview?.last_results ? overview.last_results.failed + overview.last_results.blocked : 0;
  const openTest = tests.find((t) => t.id === panel.lastTestId);
  const hasBrief = Boolean(overview?.documents.some((d) => d.kind === 'brief'));
  const sources = sourceCount(overview);

  return (
    <main className="flex h-dvh min-h-0">
      <section aria-label="New session" className={chatColumnClass(view, panelInView)} style={width.style}>
        <header className="flex h-14 shrink-0 items-center gap-2 border-b border-slate-200 px-4">
          <MenuButton className="-ml-2" />
          <p className="min-w-0 flex-1 truncate text-sm font-medium text-slate-900">New session</p>
          <ShowDetails view={view} onShow={() => setView('both')} onOpen={() => setPanelInView(true)} />
        </header>
        <div className="min-h-0 flex-1 overflow-y-auto">
          <div className="mx-auto w-full max-w-2xl px-5 pb-8 pt-10 lg:pt-[13vh]">
            <span className="mb-5 flex h-10 w-10 items-center justify-center rounded-xl border border-slate-200 bg-white text-slate-700 shadow-xs">
              <Layers className="h-5 w-5" />
            </span>
            <h1 className="wt-serif break-words text-3xl font-semibold tracking-tight text-slate-900">{project?.name ?? '…'}</h1>
            <div className="mb-6 mt-2 min-h-5">{overview && <Counts overview={overview} />}</div>

            {error && (
              <Notice tone="error" className="mb-4">
                {error}
              </Notice>
            )}
            <Composer
              value={text}
              onChange={setText}
              onSend={() => begin(text)}
              busy={busy}
              commands
              tools={project && <ModelPicker project={project} onProject={setProject} compact />}
              autoFocus
              placeholder="Ask me to test something, like the checkout flow"
              menu={[
                { label: 'Attach requirements (txt, md, docx)', icon: <FileText className="h-4 w-4" />, onSelect: addDocument },
                { label: 'Attach code (GitHub or ZIP)', icon: <FileCode2 className="h-4 w-4" />, onSelect: () => setCodeOpen(true) },
                { label: 'Test accounts', icon: <KeyRound className="h-4 w-4" />, onSelect: () => showTab('setup') },
              ]}
            />
            {project && <ProjectLine name={project.name} overview={overview} />}

            {overview && (
              <>
                <h2 className="mb-3 mt-8 text-sm font-medium text-slate-500">Suggested</h2>
                <div className="-mx-5 flex snap-x gap-3 overflow-x-auto scroll-smooth px-5 pb-3" role="group" aria-label="Suggested">
                  {wrong > 0 && (
                    <StartCard
                      narrow
                      title={`Sort out ${plural(wrong, 'failure')}`}
                      hint="Website or test?"
                      action="/failures"
                      onClick={() => begin('/failures')}
                      picture={<Paper><Line width="w-3/4" /><span className="block text-red-600">✕ Did not pass</span><Line width="w-1/2" /></Paper>}
                    />
                  )}
                  {!hasBrief && (
                    <StartCard
                      narrow
                      title="Learn the website"
                      hint="Writes the brief"
                      action="/setup"
                      onClick={() => begin('/setup')}
                      picture={<Paper><span className="block text-slate-700">What it is for</span><Line width="w-5/6" /><Line width="w-2/3" /></Paper>}
                    />
                  )}
                  <StartCard
                    narrow
                    title={overview.tests === 0 ? 'Plan the first tests' : 'Test something new'}
                    hint={plural(overview.tests, 'test')}
                    action="/plan"
                    onClick={() => (overview.tests === 0 ? begin('/plan') : write('/plan '))}
                    picture={<Paper><span className="block">☐ Sign up</span><span className="block">☐ Checkout</span><Line width="w-1/2" /></Paper>}
                  />
                  {sources < 2 && (
                    <StartCard
                      narrow
                      title={overview.code_source ? 'Add your documents' : 'Read the code'}
                      hint={`${sources} of 2 sources`}
                      progress={sources / 2}
                      action="Add …"
                      onClick={() => (overview.code_source ? addDocument() : setCodeOpen(true))}
                      picture={<Paper><span className="block">▸ app/</span><span className="block">▸ components/</span><Line width="w-1/2" /></Paper>}
                    />
                  )}
                  {overview.tests > 0 && (
                    <StartCard
                      narrow
                      title="Run the tests"
                      hint={`${plural(overview.tests, 'test')}, none that changes data`}
                      action="/run"
                      onClick={() => begin('/run')}
                      picture={<Paper><span className="block text-emerald-700">✓ Passed</span><Line width="w-3/4" /><Line width="w-1/2" /></Paper>}
                    />
                  )}
                  {overview.pages > 0 && (
                    <StartCard
                      narrow
                      title="Look at the site again"
                      hint={`${plural(overview.pages, 'page')} known`}
                      action="/explore"
                      onClick={() => begin('/explore')}
                      picture={<Paper><span className="block rounded bg-slate-100 px-1.5 py-0.5">https://</span><Line width="w-1/2" /></Paper>}
                    />
                  )}
                </div>
              </>
            )}
          </div>
        </div>
      </section>

      {view === 'both' && <Splitter percent={width.percent} onChange={width.change} />}
      <DetailsPanel
        tab={tab}
        testTitle={openTest && plainTitle(openTest.title)}
        onTab={go}
        bar={<PanelBar panel={panel} test={tests.find((t) => t.id === panel.testId)} projectId={projectId} project={project} overview={overview} />}
        tabs={overview?.last_results ? undefined : ['setup', 'exploration', 'plan']}
        projectId={projectId}
        overview={overview}
        view={view}
        onView={setView}
        inView={panelInView}
        onBack={() => setPanelInView(false)}
      >
        {tab === 'setup' && project && (
          <SetupPanel project={project} overview={overview} onAttachCode={() => setCodeOpen(true)} onAttachDocument={addDocument} />
        )}
        {tab === 'exploration' && <ExplorationPanel session={null} project={project} lastJobId={overview?.crawl_job_id} busy={busy} onAsk={begin} onAttachCode={() => setCodeOpen(true)} />}
        {tab === 'plan' && (
          <PlanPanel
            session={null}
            project={project}
            tests={tests}
            login={overview?.login}
            busy={busy}
            onApply={(ids, run, confirm) => void act((id) => applyPlan(id, { test_case_ids: ids, run, confirm_destructive: confirm }))}
            onPlan={() => begin('/plan')}
            onEdit={() => showTab('tests')}
          />
        )}
        {tab === 'run' && overview && (
          <RunPanel session={null} project={project} overview={overview} tests={tests} busy={busy} onRun={startTests} onAsk={begin} onTest={changeTest} onSettings={() => go('behavior')} lastRunIds={overview.last_results?.run_ids} onOpenTest={(runId, testId) => go('test', runId, testId)} onShowTests={() => go('tests')} />
        )}
        <ExtraTab
          panel={panel}
          session={null}
          project={project}
          onProject={setProject}
          overview={overview}
          tests={tests}
          busy={busy}
          onRun={startTests}
          onTest={changeTest}
          onAsk={begin}
          onWrite={write}
          onAttachCode={() => setCodeOpen(true)}
          onAttachDocument={addDocument}
        />
      </DetailsPanel>

      {codeOpen && (
        <AttachCodeDialog
          projectId={projectId}
          firstFile={null}
          onClose={() => setCodeOpen(false)}
          onAttach={async (code) => start((id) => attachCode(id, code))}
        />
      )}
    </main>
  );
}
