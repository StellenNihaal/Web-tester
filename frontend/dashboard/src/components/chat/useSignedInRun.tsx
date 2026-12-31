import { useState, type ReactNode } from 'react';
import type { LoginState } from '../../api/projectHomeApi';
import type { Project } from '../../api/projects';
import type { TestCaseRecord } from '../../api/testGeneration';
import { LiveLoginDialog } from './LiveLoginDialog';

/** Asks for the login first when tests need one and there is none that works. */
export function useSignedInRun(project: Project | null, login: LoginState | null | undefined) {
  const [waiting, setWaiting] = useState<{ label: string; start: () => void } | null>(null);

  const run = (tests: TestCaseRecord[], label: string, start: () => void) => {
    const needsLogin = tests.some((t) => t.module_type === 'frontend' && t.structured_definition?.session === 'authenticated');
    // `undefined`: not known yet, so nobody is asked for nothing.
    if (project && needsLogin && login !== undefined && (login === null || login.state === 'failed')) setWaiting({ label, start });
    else start();
  };
  const dialog: ReactNode = waiting && project && (
    <LiveLoginDialog
      project={project}
      profileId={login?.profile_id ?? null}
      onClose={() => setWaiting(null)}
      run={{
        label: waiting.label,
        start: () => {
          setWaiting(null);
          waiting.start();
        },
      }}
    />
  );
  return { run, dialog };
}
