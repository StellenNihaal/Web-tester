import type { LoginState } from '../../api/projectHomeApi';
import type { Project } from '../../api/projects';
import { Notice } from '../ui';
import { LiveLoginDialog } from './LiveLoginDialog';
import type { Login } from './useLogin';

/** What went wrong with a login, and the live browser in which a person can do it. */
export function LoginHelp({ project, login, attempt, onSaved, className = '' }: { project: Project; login: LoginState | null; attempt: Login; onSaved?: () => void; className?: string }) {
  return (
    <>
      {attempt.problem && (
        <div className={className}>
          <Notice tone="warning">
            <p>{attempt.problem}</p>
            <p className="mt-2">
              Does the site ask for a code, a CAPTCHA or Google?{' '}
              <button type="button" className="font-medium underline" onClick={attempt.openBrowser}>
                Open Live Browser
              </button>
            </p>
          </Notice>
        </div>
      )}
      {attempt.byHand && <LiveLoginDialog project={project} profileId={login?.profile_id ?? null} onClose={attempt.closeBrowser} onSaved={onSaved} />}
    </>
  );
}
