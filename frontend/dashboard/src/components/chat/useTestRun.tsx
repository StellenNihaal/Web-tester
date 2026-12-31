import { useState, type ReactNode } from 'react';
import type { ProjectOverview } from '../../api/projectHomeApi';
import type { Project } from '../../api/projects';
import type { TestCaseRecord } from '../../api/testGeneration';
import { ConfirmDialog, useToast } from '../ui';
import { useSignedInRun } from './useSignedInRun';

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

/** A live site never runs tests that change data. */
export const mayRun = (project: Project, test: TestCaseRecord) => !(test.is_destructive && project.environment_type === 'production');

/** Starts tests after the questions that belong to it: changed data and a missing login. */
export function useTestRun(project: Project, overview: ProjectOverview | null, onRun: (ids: number[], confirmDestructive: boolean) => void) {
  const { showToast } = useToast();
  const signedIn = useSignedInRun(project, overview ? overview.login : undefined);
  const [asking, setAsking] = useState<TestCaseRecord[] | null>(null);

  const go = (tests: TestCaseRecord[]) =>
    signedIn.run(tests, `Run ${plural(tests.length, 'Test')}`, () => onRun(tests.map((t) => t.id), tests.some((t) => t.is_destructive)));

  const run = (wanted: TestCaseRecord[]) => {
    const tests = wanted.filter((t) => mayRun(project, t) && t.approval_status !== 'rejected');
    if (tests.length === 0) {
      showToast({ title: 'Nothing to run', message: 'These tests were deleted or rejected, or change data on a live site.', variant: 'error' });
      return;
    }
    if (tests.length < wanted.length) {
      showToast({ title: `${plural(wanted.length - tests.length, 'test')} left out`, message: 'Deleted, rejected, or it changes data on a live site.', variant: 'info' });
    }
    if (tests.some((t) => t.is_destructive)) setAsking(tests);
    else go(tests);
  };

  const all = asking?.length ?? 0;
  const changing = asking?.filter((t) => t.is_destructive).length ?? 0;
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
        danger
        title="These tests change data"
        message={`${changing} of the ${plural(all, 'test')} can create, change or delete data on ${project.base_url}. Go on only if that is a test system.`}
        confirmLabel="Run"
      />
    </>
  );
  return { run, dialogs };
}
