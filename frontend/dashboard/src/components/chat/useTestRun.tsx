import { useState, type ReactNode } from 'react';
import type { ProjectOverview } from '../../api/projectHomeApi';
import type { Project } from '../../api/projects';
import type { TestCaseRecord } from '../../api/testGeneration';
import { ConfirmDialog, useToast } from '../ui';
import { useSignedInRun } from './useSignedInRun';

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

/** A live site never runs tests that change data. */
export const mayRun = (project: Project, test: TestCaseRecord) => !(test.is_destructive && project.environment_type === 'production');

/** Starts tests after the questions that belong to it: approval, changed data, and a missing login. */
export function useTestRun(project: Project, overview: ProjectOverview | null, onRun: (ids: number[], confirmDestructive: boolean) => void) {
  const { showToast } = useToast();
  const signedIn = useSignedInRun(project, overview ? overview.login : undefined);
  const [asking, setAsking] = useState<TestCaseRecord[] | null>(null);

  const go = (tests: TestCaseRecord[]) =>
    signedIn.run(tests, `Run ${plural(tests.length, 'Test')}`, () => onRun(tests.map((t) => t.id), tests.some((t) => t.is_destructive)));

  /** Tests that run again never become approved by it: `approve` is for tests somebody chose from the list. */
  const run = (wanted: TestCaseRecord[], { approve = false } = {}) => {
    const tests = wanted.filter((t) => mayRun(project, t) && t.approval_status !== 'rejected' && (approve || t.approval_status === 'approved'));
    if (tests.length === 0) {
      showToast({ title: 'Nothing to run', message: 'These tests were deleted, are not approved any more, or change data on a live site.', variant: 'error' });
      return;
    }
    if (tests.length < wanted.length) {
      showToast({ title: `${plural(wanted.length - tests.length, 'test')} left out`, message: 'Not approved any more, or it changes data on a live site.', variant: 'info' });
    }
    if (tests.some((t) => t.is_destructive || t.approval_status !== 'approved')) setAsking(tests);
    else go(tests);
  };

  const all = asking?.length ?? 0;
  const changing = asking?.filter((t) => t.is_destructive).length ?? 0;
  const unapproved = asking?.filter((t) => t.approval_status !== 'approved').length ?? 0;
  const dialogs: ReactNode = (
    <>
      {signedIn.dialog}
      <ConfirmDialog
        open={asking !== null}
        onClose={() => setAsking(null)}
        onConfirm={() => {
          const tests = asking ?? [];
          setAsking(null);
          go(tests);
        }}
        danger={changing > 0}
        title={changing > 0 ? 'These tests change data' : 'Approve and run these tests?'}
        message={[
          changing > 0 && `${changing} of the ${plural(all, 'test')} can create, change or delete data on ${project.base_url}. Go on only if that is a test system.`,
          unapproved > 0 && `${unapproved} of the ${plural(all, 'test')} ${unapproved === 1 ? 'is' : 'are'} not approved yet. Running approves ${unapproved === 1 ? 'it' : 'them'}, so read ${unapproved === 1 ? 'it' : 'them'} first.`,
        ]
          .filter(Boolean)
          .join(' ')}
        confirmLabel={unapproved > 0 ? 'Approve and Run' : 'Run'}
      />
    </>
  );
  return { run, dialogs };
}
