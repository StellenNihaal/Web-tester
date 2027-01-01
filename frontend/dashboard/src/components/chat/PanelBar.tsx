import type { ReactNode } from 'react';
import { ArrowLeft, ArrowRight, Info, Link2 } from 'lucide-react';
import type { ProjectOverview } from '../../api/projectHomeApi';
import type { Project } from '../../api/projects';
import type { TestCaseRecord } from '../../api/testGeneration';
import { shortAgo } from '../dateTime';
import { copyText } from '../copyText';
import { useToast } from '../ui';
import { deviceLabel } from '../settings/devices';
import { BAR_ACTION_ID } from './barActionId';
import { placeAddress } from './places';
import { projectType, sourceCount } from './SetupPanel';
import type { Panel } from './usePanel';

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

const EVERYONE = 'Counts for everyone who uses this project.';

function state(tab: string, overview: ProjectOverview, project: Project | null, test?: TestCaseRecord): { text: string; hint: string; marks?: { text: string; color: string }[] } | null {
  switch (tab) {
    case 'sources': {
      const count = sourceCount(overview);
      return { text: count === 0 ? 'No sources yet' : `${count} of 2 sources`, hint: 'The code and your documents. The more the agent knows, the better the tests.' };
    }
    case 'tests': {
      const { failed, blocked } = overview.latest;
      return {
        text: overview.tests === 0 ? 'No tests yet' : plural(overview.tests, 'test'),
        marks: [
          ...(failed > 0 ? [{ text: `${failed} failed`, color: 'bg-red-500' }] : []),
          ...(blocked > 0 ? [{ text: `${blocked} blocked`, color: 'bg-amber-500' }] : []),
        ],
        hint: 'Nothing runs before you start it, except schedules and tests that run by themselves.',
      };
    }
    case 'runs': {
      const last = overview.last_results?.finished_at;
      return { text: overview.runs === 0 ? 'No runs yet' : `${plural(overview.runs, 'run')}${last ? ` · last run ${shortAgo(last)}` : ''}`, hint: 'Every run is kept here with its results.' };
    }
    case 'insights': {
      const { passed, failed, blocked } = overview.latest;
      const ran = passed + failed + blocked;
      return ran === 0 ? null : { text: `${Math.round((passed / ran) * 100)}% passing · ${failed + blocked} to fix`, hint: 'By the newest result of each test.' };
    }
    case 'case':
      return { text: test?.structured_definition?.test_case_id || (test ? `Test #${test.id}` : 'Test case'), hint: 'What the test does and expects. You can change it, or take it out of use.' };
    case 'report':
      return { text: 'Everything that was recorded', hint: 'The whole run with its evidence, as PDF or CSV too.' };
    case 'bugs':
      return { text: 'Found by the tests', hint: 'A possible bug is a check that failed; the test may be wrong. A confirmed one was checked.' };
    case 'website':
      return { text: overview.pages === 0 ? 'No pages yet' : plural(overview.pages, 'page'), hint: 'What was found on the website. Tests are written for these pages.' };
    case 'api':
      return { text: 'Endpoints and API login', hint: 'Tests are written for the endpoints that are listed here.' };
    case 'seo':
      return { text: 'Public pages, seen as on a phone', hint: 'It only reads: nothing is clicked, filled in or changed.' };
    case 'code':
      return { text: overview.code_source ?? 'No code read yet', hint: 'The code is only read. It is never run or changed.' };
    case 'test':
      return { text: test?.structured_definition?.test_case_id || (test ? `Test #${test.id}` : 'Test case'), hint: 'The plan of the test, what the browser did, and how it ended.' };
    case 'github':
      return { text: { none: 'Not connected', key: 'Waiting for the first run', connected: 'Connected' }[overview.github ?? 'none'], hint: 'A workflow in your repository starts the tests here and waits for the result.' };
    case 'general':
      return project && { text: `${projectType(project, overview)}${project.extra_instructions ? ' · with extra instructions' : ''}`, hint: EVERYONE };
    case 'environment':
      return project && { text: `${plural(overview.environments ?? 1, 'environment')} · ${project.environment_name ?? 'default'} ${project.base_url.replace(/^https?:\/\//, '')}`, hint: `Tests run on the default environment. ${EVERYONE}` };
    case 'behavior':
      return project && { text: `${deviceLabel(project.device)} · ${project.login_once_per_run === false ? 'signs in for each test' : 'signs in once per run'}`, hint: EVERYONE };
    case 'files':
      return { text: overview.test_files.length === 0 ? 'No files yet' : plural(overview.test_files.length, 'file'), hint: 'Tests can upload these to your website, and nothing else from this computer.' };
    default:
      return null;
  }
}

function BarButton({ label, onClick, children }: { label: string; onClick?: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      disabled={!onClick}
      onClick={onClick}
      className="rounded-lg p-1.5 text-slate-600 hover:bg-slate-100 disabled:text-slate-300 disabled:hover:bg-transparent"
    >
      {children}
    </button>
  );
}

/** Below the tabs that the + menu opens: back, forward, how much there is, and a link to exactly this view. */
export function PanelBar({ panel, test, projectId, project, overview }: { panel: Panel; /** The one that is open. */ test?: TestCaseRecord; projectId: number; project: Project | null; overview: ProjectOverview | null }) {
  const { showToast } = useToast();
  const now = overview && state(panel.tab, overview, project, test);
  const copy = async () => {
    const link = `${window.location.origin}${placeAddress(projectId, panel.tab, { run: panel.runId, test: panel.testId, bug: panel.bugId })}`;
    try {
      await copyText(link);
      showToast({ title: 'Link copied', message: 'It opens this view for everyone who can open the project.', variant: 'success' });
    } catch {
      showToast({ title: 'The browser does not allow copying', message: link, variant: 'error' });
    }
  };
  return (
    <div className="flex h-11 shrink-0 items-center gap-1 border-b border-slate-200 px-4 text-sm text-slate-600">
      <BarButton label="Back" onClick={panel.back}>
        <ArrowLeft className="h-4 w-4" />
      </BarButton>
      <BarButton label="Forward" onClick={panel.forward}>
        <ArrowRight className="h-4 w-4" />
      </BarButton>
      {now && (
        <p className="ml-2 flex min-w-0 items-center gap-1.5">
          <span className="truncate">{now.text}</span>
          {now.marks?.map((m) => (
            <span key={m.text} className="flex shrink-0 items-center gap-1.5 font-medium text-slate-900">
              <span className="font-normal text-slate-500" aria-hidden="true">·</span>
              <span className={`h-1.5 w-1.5 rounded-sm ${m.color}`} aria-hidden="true" />
              {m.text}
            </span>
          ))}
          <span title={now.hint} role="img" aria-label={now.hint} className="shrink-0">
            <Info className="h-3.5 w-3.5 text-slate-400" />
          </span>
        </p>
      )}
      <span id={BAR_ACTION_ID} className="ml-auto shrink-0" />
      <BarButton label="Copy link to this view" onClick={() => void copy()}>
        <Link2 className="h-4 w-4 -rotate-45" />
      </BarButton>
    </div>
  );
}
