import { TriangleAlert } from 'lucide-react';
import type { LoginState } from '../../api/projectHomeApi';
import type { Project } from '../../api/projects';
import { Button } from '../ui';
import { LoginHelp } from './LoginHelp';
import { useLogin } from './useLogin';

/** The login does not work, or tests stopped at it. */
export function LoginBanner({ project, login, blocked, busy, onRerun }: { project: Project; login: LoginState | null; blocked: number; busy: boolean; onRerun: () => void }) {
  const attempt = useLogin(project.id, login);
  const needed = blocked > 0 || login?.state === 'failed';
  return (
    <>
    {needed && <section aria-label="Login" className="wt-card rounded-xl border border-slate-200 bg-white p-4">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
        <div className="flex min-w-0 flex-1 basis-60 gap-3">
          <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-500" aria-hidden="true" />
          <div>
            <h3 className="text-sm font-medium text-slate-900">
              {blocked > 0 ? `${blocked} test${blocked === 1 ? ' is' : 's are'} blocked at sign-in` : 'Your login does not work'}
            </h3>
            <p className="mt-0.5 text-xs leading-relaxed text-slate-500">
              {login ? `The website did not accept the login “${login.name}”.` : 'These tests need a login, and the project has none.'}{' '}
              {blocked > 1 ? 'Updating it unblocks all of them.' : 'What is behind the login cannot be tested until you update it.'}
            </p>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant={blocked > 0 ? 'secondary' : 'primary'} onClick={attempt.openBrowser}>
            {login ? 'Update Test Account' : 'Add Test Account'}
          </Button>
          {blocked > 0 && (
            <Button size="sm" disabled={busy} onClick={onRerun}>
              Re-Run {blocked} Blocked
            </Button>
          )}
        </div>
      </div>
    </section>}
      {/* Stays when the login works again: its window still says so. */}
      <LoginHelp project={project} login={login} attempt={attempt} />
    </>
  );
}
