import { CircleCheck, Play } from 'lucide-react';
import { Button, Modal, Notice } from '../ui';
import { LiveBrowser } from './LiveBrowser';
import { useLiveLogin } from './useLiveLogin';

export interface LiveLoginDialogProps {
  project: { id: number; name: string };
  /** The saved login to renew. Without one, a new login is made. */
  profileId: number | null;
  onClose: () => void;
  onSaved?: () => void;
  /** Tests that wait for the login. */
  run?: { label: string; start: () => void };
}

/** Logging in to the tested website in a browser inside the app. Later tests start already signed in. */
export function LiveLoginDialog({ project, profileId, onClose, onSaved, run }: LiveLoginDialogProps) {
  const { live, picture, error, send, save, again } = useLiveLogin(project.id, profileId);
  const saved = live?.state === 'saved';
  const ended = saved || live?.state === 'failed' || live?.state === 'closed' || Boolean(error);
  const close = () => {
    if (saved) onSaved?.();
    onClose();
  };

  return (
    <Modal
      open
      onClose={close}
      title={`Log in to ${project.name}`}
      maxWidthClass="max-w-4xl"
      footer={
        <>
          <span className="mr-auto">
            {ended && (
              <Button variant="secondary" onClick={again}>
                Log In Again
              </Button>
            )}
          </span>
          {run && !saved && (
            <Button variant="ghost" onClick={run.start}>
              Run Without Login
            </Button>
          )}
          {saved ? (
            <Button icon={run && <Play className="h-3.5 w-3.5" />} onClick={run ? run.start : close}>
              {run ? run.label : 'Done'}
            </Button>
          ) : (
            !ended && (
              <Button disabled={live?.state !== 'open'} loading={live?.state === 'checking'} onClick={() => void save()}>
                Save This Login
              </Button>
            )
          )}
        </>
      }
    >
      {saved ? (
        <div role="status" className="flex flex-col items-center px-4 py-16 text-center">
          <CircleCheck className="h-9 w-9 text-emerald-600" aria-hidden="true" />
          <h3 className="mt-4 text-lg font-medium text-slate-900">Login captured</h3>
          <p className="mt-1 text-sm text-slate-600">Future test runs for this project will start already signed in.</p>
          <p className="mt-4 max-w-full break-all text-xs text-slate-500">{live.message}</p>
        </div>
      ) : ended ? (
        <Notice tone="warning">{error ?? live?.message}</Notice>
      ) : (
        <div className="space-y-3">
          <p role="status" className={live?.signed_in && !live.message ? 'font-medium text-emerald-800' : 'text-slate-600'}>
            {live?.message ||
              (live?.signed_in
                ? 'You seem to be logged in. Save this login when you see your account.'
                : 'Your turn: log in below, with a code or Google too if the website asks. What you type is not stored.')}
          </p>
          <LiveBrowser live={live} picture={picture} onEvent={(event) => void send(event)} />
        </div>
      )}
    </Modal>
  );
}
