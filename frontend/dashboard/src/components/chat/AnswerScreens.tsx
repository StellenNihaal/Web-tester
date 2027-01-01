import { useState, type ReactNode } from 'react';
import { AppWindow, BookOpen, Bug, CalendarClock, ChartLine, ChartNoAxesColumn, ChevronDown, ChevronRight, Compass, FileCode2, FileText, FolderGit2, Globe, KeyRound, ListChecks, MonitorPlay, Paperclip, Play, SearchCheck, Server, Settings2, SlidersHorizontal, SquareMenu, UserPlus } from 'lucide-react';
import type { ScreenId } from '../../api/chatApi';
import type { ProjectOverview } from '../../api/projectHomeApi';
import type { Project } from '../../api/projects';
import { ShareDialog } from '../layout/ShareDialog';
import { ScheduleForm } from '../testing/ScheduleForm';
import { useToast } from '../ui';
import { AccountForm } from './AccountForm';
import type { DetailsTab } from './DetailsPanel';
import { LiveLoginDialog } from './LiveLoginDialog';

export interface ScreenActions {
  project: Project | null;
  overview: ProjectOverview | null;
  onShow: (tab: DetailsTab) => void;
  /** A login was saved here. */
  onLogin: () => void;
  onAttachCode: () => void;
  onAttachDocument: () => void;
}

const icon = 'h-4 w-4';
const SCREENS: Record<ScreenId, { label: string; hint: string; icon: ReactNode; /** Opened beside the conversation. */ tab?: DetailsTab }> = {
  add_login: { label: 'Login for the website', hint: 'Stored encrypted. The AI never sees it.', icon: <KeyRound className={icon} /> },
  live_login: { label: 'Log in yourself', hint: 'In a live browser, for Google, a one-time code or a CAPTCHA.', icon: <MonitorPlay className={icon} /> },
  attach_code: { label: 'Connect your code', hint: 'A public GitHub repository or a ZIP file.', icon: <FileCode2 className={icon} /> },
  attach_document: { label: 'Attach requirements', hint: 'A txt, md or docx file.', icon: <FileText className={icon} /> },
  schedule: { label: 'Schedule the tests', hint: 'Every hour, day, week or month.', icon: <CalendarClock className={icon} /> },
  share: { label: 'Share the project', hint: 'Give a colleague access.', icon: <UserPlus className={icon} /> },
  plan: { label: 'Test plan', hint: 'Read, tick and run tests.', icon: <ListChecks className={icon} />, tab: 'plan' },
  run: { label: 'Newest run', hint: 'Results, step by step.', icon: <Play className={icon} />, tab: 'run' },
  exploration: { label: 'Exploration', hint: 'The pages I found and what they do.', icon: <Compass className={icon} />, tab: 'exploration' },
  tests: { label: 'Test Cases', hint: 'Every test with its latest result.', icon: <SquareMenu className={icon} />, tab: 'tests' },
  runs: { label: 'Test Runs', hint: 'Past runs and their results.', icon: <ChartNoAxesColumn className={icon} />, tab: 'runs' },
  insights: { label: 'Insights', hint: 'Results over time, and what to do next.', icon: <ChartLine className={icon} />, tab: 'insights' },
  sources: { label: 'Sources', hint: 'Code, documents and API description.', icon: <BookOpen className={icon} />, tab: 'sources' },
  general: { label: 'General settings', hint: 'AI model, name and extra instructions.', icon: <Settings2 className={icon} />, tab: 'general' },
  environment: { label: 'Environments', hint: 'The addresses of the website.', icon: <Globe className={icon} />, tab: 'environment' },
  behavior: { label: 'Run Behavior', hint: 'Screen size, phone and logins of a run.', icon: <SlidersHorizontal className={icon} />, tab: 'behavior' },
  files: { label: 'Test Files', hint: 'Files that upload tests may use.', icon: <Paperclip className={icon} />, tab: 'files' },
  github: { label: 'GitHub Action', hint: 'Test every pull request.', icon: <FolderGit2 className={icon} />, tab: 'github' },
  website: { label: 'Website', hint: 'Explore again, see the pages and write tests for some of them.', icon: <AppWindow className={icon} />, tab: 'website' },
  api: { label: 'API', hint: 'Import your API, save its login and test its endpoints.', icon: <Server className={icon} />, tab: 'api' },
  seo: { label: 'SEO Check', hint: 'Can Google find, read and show your pages?', icon: <SearchCheck className={icon} />, tab: 'seo' },
  code: { label: 'Code Analysis', hint: 'Likely bugs found in your source code.', icon: <FileCode2 className={icon} />, tab: 'code' },
  bugs: { label: 'Bugs', hint: 'Every problem the tests have found.', icon: <Bug className={icon} />, tab: 'bugs' },
};

/** Forms and screens inside an answer. The newest answer shows its login form at once; in older ones it is folded up. */
export function AnswerScreens({ ids, isLast, busy, actions }: { ids: ScreenId[]; isLast: boolean; busy: boolean; actions: ScreenActions }) {
  const { project, overview } = actions;
  const { showToast } = useToast();
  const [open, setOpen] = useState<boolean | null>(null);
  const [dialog, setDialog] = useState<'live_login' | 'schedule' | 'share' | null>(null);
  if (!project) return null;
  const formOpen = open ?? isLast;
  const close = () => setDialog(null);

  const use = (id: ScreenId) => {
    const { tab } = SCREENS[id];
    if (tab) actions.onShow(tab);
    else if (id === 'add_login') setOpen(!formOpen);
    else if (id === 'attach_code') actions.onAttachCode();
    else if (id === 'attach_document') actions.onAttachDocument();
    else setDialog(id as 'live_login' | 'schedule' | 'share');
  };

  return (
    <>
      <ul aria-label="Do it here" className="wt-card divide-y divide-slate-100 overflow-hidden rounded-xl border border-slate-200 bg-white">
        {ids.filter((id) => id in SCREENS).map((id) => {
          const screen = SCREENS[id];
          const isForm = id === 'add_login';
          const Arrow = isForm && formOpen ? ChevronDown : ChevronRight;
          return (
            <li key={id}>
              <button
                type="button"
                disabled={busy}
                aria-expanded={isForm ? formOpen : undefined}
                onClick={() => use(id)}
                className="flex w-full items-center gap-3 px-4 py-3 text-left text-sm hover:bg-slate-50 disabled:opacity-50"
              >
                <span className="shrink-0 text-slate-500" aria-hidden="true">
                  {screen.icon}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block font-medium text-slate-900">{screen.label}</span>
                  <span className="block text-xs text-slate-500">{screen.hint}</span>
                </span>
                <Arrow className="h-4 w-4 shrink-0 text-slate-400" aria-hidden="true" />
              </button>
              {isForm && formOpen && (
                <div className="border-t border-slate-100 px-4 py-4 text-sm">
                  <AccountForm
                    project={project}
                    onSaved={() => {
                      setOpen(false);
                      actions.onLogin();
                    }}
                  />
                </div>
              )}
            </li>
          );
        })}
      </ul>
      {dialog === 'live_login' && <LiveLoginDialog project={project} profileId={overview?.login?.profile_id ?? null} onClose={close} onSaved={actions.onLogin} />}
      {dialog === 'share' && <ShareDialog projectId={project.id} projectName={project.name} mayShare={overview?.may_share ?? false} onClose={close} />}
      {dialog === 'schedule' && (
        <ScheduleForm
          schedule={null}
          projects={[project]}
          onClose={close}
          onSaved={() => {
            close();
            showToast({ title: 'Schedule created', message: 'The tests now run by themselves.', variant: 'success' });
          }}
        />
      )}
    </>
  );
}
