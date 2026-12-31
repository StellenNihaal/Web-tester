import { useEffect, useState } from 'react';
import { Bug, ChevronDown, ClipboardCopy, FolderGit2, TicketPlus } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import type { TestResultRecord } from '../../api/executions';
import type { Project } from '../../api/projects';
import { fetchBugReports } from '../../api/reports';
import type { TestCaseRecord } from '../../api/testGeneration';
import { copyText } from '../copyText';
import { shortDateTime } from '../dateTime';
import { plainTitle } from '../testing/grouping';
import { testingPath } from '../testing/testingPaths';
import { useToast } from '../ui';
import { Popover } from './Popover';

/** The failure as a ticket: what was done, expected and seen. */
function ticketText(project: Project, test: TestCaseRecord | undefined, result: TestResultRecord, sentences: string[]): { title: string; body: string } {
  const title = plainTitle(test?.title ?? result.test_title ?? 'A test');
  const outcomes = result.step_outcomes ?? [];
  const mark = (i: number) => (outcomes[i] === 'failed' || outcomes[i] === 'error' ? ' **(did not work)**' : '');
  return {
    title: `${title}: ${result.status === 'failed' ? 'does not work' : 'could not be tested'}`,
    body: [
      '## What happened',
      result.explanation ?? result.error_description ?? result.actual_result ?? '',
      '## Steps',
      sentences.map((s, i) => `${i + 1}. ${s}${mark(i)}`).join('\n'),
      '## Expected',
      test?.expected_result ?? '',
      '## Where',
      `${String(result.response_snapshot?.final_url ?? result.response_snapshot?.page_url ?? project.base_url)}\nTested ${shortDateTime(result.executed_at)}, run #${result.test_run_id}`,
    ].join('\n\n'),
  };
}

const GITHUB = /^(?:https?:\/\/)?(?:www\.)?(?:github\.com\/)?([\w.-]+\/[\w.-]+?)(?:\.git|\/.*|@.*)?$/;

export interface BugTicketProps {
  project: Project;
  test: TestCaseRecord | undefined;
  result: TestResultRecord;
  sentences: string[];
  /** Where the code came from, such as "owner/repo". */
  codeSource?: string | null;
}

export function BugTicket({ project, test, result, sentences, codeSource }: BugTicketProps) {
  const navigate = useNavigate();
  const { showToast } = useToast();
  const [bugId, setBugId] = useState<number | null>(null);
  const module = test?.module_type ?? 'frontend';
  useEffect(() => {
    let left = false;
    fetchBugReports(project.id, { moduleType: module })
      .then((all) => !left && setBugId(all.find((b) => b.test_result_id === result.id)?.id ?? null))
      .catch(() => undefined); // The other two ways need no report.
    return () => {
      left = true;
    };
  }, [project.id, module, result.id]);

  const { title, body } = ticketText(project, test, result, sentences);
  const repository = codeSource && !/\.zip$/i.test(codeSource) ? GITHUB.exec(codeSource.trim())?.[1] : undefined;
  const copy = async () => {
    try {
      await copyText(`# ${title}\n\n${body}`);
      showToast({ title: 'Ticket copied', message: 'Paste it into Jira, Linear, Trello or an email.', variant: 'success' });
    } catch {
      showToast({ title: 'The browser does not allow copying', variant: 'error' });
    }
  };
  const item = 'flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-sm text-slate-800 hover:bg-slate-100';
  return (
    <Popover
      width={264}
      above
      grow
      trigger={(props) => (
        <button {...props} type="button" aria-haspopup="menu" className="flex h-9 w-full items-center justify-center gap-2 whitespace-nowrap rounded-lg border border-slate-200 bg-white px-3 text-sm font-medium text-slate-900 hover:bg-slate-50">
          <TicketPlus className="h-4 w-4" aria-hidden="true" />
          Create Bug Ticket
          <ChevronDown className="h-4 w-4" aria-hidden="true" />
        </button>
      )}
    >
      {(close) => (
        <div role="menu" aria-label="Bug ticket">
          {bugId && (
            <button type="button" role="menuitem" className={item} onClick={() => navigate(testingPath(module, 'bugs', { projectId: project.id, id: bugId }))}>
              <Bug className="h-4 w-4" aria-hidden="true" />
              Open the bug report
            </button>
          )}
          <button
            type="button"
            role="menuitem"
            className={item}
            onClick={() => {
              close();
              void copy();
            }}
          >
            <ClipboardCopy className="h-4 w-4" aria-hidden="true" />
            Copy as a ticket
          </button>
          {repository && (
            <a
              role="menuitem"
              className={item}
              href={`https://github.com/${repository}/issues/new?title=${encodeURIComponent(title)}&body=${encodeURIComponent(body.slice(0, 5000))}`}
              target="_blank"
              rel="noreferrer"
              onClick={close}
            >
              <FolderGit2 className="h-4 w-4" aria-hidden="true" />
              Fill in a GitHub issue
            </a>
          )}
        </div>
      )}
    </Popover>
  );
}
