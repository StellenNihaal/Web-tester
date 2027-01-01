import type { ChatSession } from '../../api/chatApi';
import type { ProjectOverview } from '../../api/projectHomeApi';
import type { Project } from '../../api/projects';
import type { TestCaseRecord } from '../../api/testGeneration';
import { EnvironmentSettings } from '../settings/EnvironmentSettings';
import { GeneralSettings } from '../settings/GeneralSettings';
import { GitHubAction } from '../settings/GitHubAction';
import { RunBehavior } from '../settings/RunBehavior';
import { TestFiles } from '../settings/TestFiles';
import { ApiPanel } from '../project/ApiPanel';
import { BugDetail } from '../project/BugDetail';
import { BugList } from '../project/BugList';
import { CodePanel } from '../project/CodePanel';
import { RunReport } from '../project/RunReport';
import { SeoPanel } from '../project/SeoPanel';
import { TestCasePanel } from '../project/TestCasePanel';
import { WebsitePanel } from '../project/WebsitePanel';
import { ProjectInsights } from '../testing/ProjectInsights';
import { ProjectRuns } from './ProjectRuns';
import { ProjectSources } from './ProjectSources';
import { ProjectTests } from './ProjectTests';
import { TestView } from './TestView';
import type { Panel } from './usePanel';

export interface ExtraTabProps {
  panel: Panel;
  /** null outside a conversation. */
  session: ChatSession | null;
  project: Project | null;
  /** The user has changed a setting. */
  onProject: (project: Project) => void;
  overview: ProjectOverview | null;
  tests: TestCaseRecord[];
  busy: boolean;
  /** Starts the tests, in this conversation or in a new one. */
  onRun: (ids: number[], confirmDestructive: boolean) => void;
  onAsk: (command: string) => void;
  /** Puts words into the message field, for the user to complete. */
  onWrite: (words: string) => void;
  onAttachCode: () => void;
  onAttachDocument: () => void;
  /** A test was changed. */
  onTest: (test: TestCaseRecord) => void;
}

/** What the + menu, the Settings menu and a click on a test open. */
export function ExtraTab({ panel, session, project, onProject, overview, tests, busy, onRun, onAsk, onWrite, onAttachCode, onAttachDocument, onTest }: ExtraTabProps) {
  if (!project) return null;
  const plan = () => onAsk('/plan');
  switch (panel.tab) {
    case 'sources':
      return <ProjectSources project={project} overview={overview} busy={busy} onPlan={plan} onAttachCode={onAttachCode} onAttachDocument={onAttachDocument} />;
    case 'tests':
      return <ProjectTests project={project} overview={overview} tests={tests} busy={busy} onRun={onRun} onPlan={plan} onWritePlan={() => onWrite('/plan ')} onEdit={(id) => panel.go('case', null, id)} />;
    case 'runs':
      return <ProjectRuns project={project} overview={overview} tests={tests} busy={busy} openId={panel.runId} onOpen={(id) => panel.go('runs', id)} onOpenTest={(runId, testId) => panel.go('test', runId, testId)} onRun={onRun} onAsk={onAsk} onTest={onTest} onSettings={() => panel.go('behavior')} />;
    case 'bugs':
      return panel.bugId ? <BugDetail key={panel.bugId} bugId={panel.bugId} onBack={() => panel.go('bugs')} /> : <BugList key={project.id} project={project} onOpen={(id) => panel.go('bugs', null, null, id)} />;
    case 'case':
      return panel.testId ? <TestCasePanel key={panel.testId} testCaseId={panel.testId} onBack={() => panel.go('tests')} onChanged={onTest} /> : null;
    case 'report':
      return panel.runId ? <RunReport key={panel.runId} runId={panel.runId} onBack={() => panel.go('runs')} onOpenRun={(id) => panel.go('runs', id)} /> : null;
    case 'website':
      return <WebsitePanel key={project.id} project={project} onProjectUpdated={onProject} onTests={() => panel.go('tests')} />;
    case 'api':
      return <ApiPanel key={project.id} project={project} onProjectUpdated={onProject} onTests={() => panel.go('tests')} />;
    case 'seo':
      return <SeoPanel key={project.id} project={project} />;
    case 'code':
      return <CodePanel key={project.id} project={project} onTests={() => panel.go('tests')} />;
    case 'insights':
      return <ProjectInsights project={project} overview={overview} tests={tests} busy={busy} onAsk={onAsk} onRun={onRun} onTab={panel.go} />;
    case 'test':
      return panel.runId && panel.testId ? (
        <TestView key={`${panel.runId}-${panel.testId}`} project={project} overview={overview} session={session} tests={tests} runId={panel.runId} testCaseId={panel.testId} busy={busy} onRun={onRun} onAsk={onAsk} onTest={onTest} onSettings={() => panel.go('behavior')} />
      ) : null;
    case 'general':
      return <GeneralSettings key={project.id} project={project} overview={overview} onProject={onProject} />;
    case 'environment':
      return <EnvironmentSettings key={project.id} project={project} onProject={onProject} />;
    case 'behavior':
      return <RunBehavior project={project} onProject={onProject} />;
    case 'files':
      return <TestFiles project={project} files={overview?.test_files ?? []} />;
    case 'github':
      return <GitHubAction project={project} overview={overview} />;
    default:
      return null;
  }
}
