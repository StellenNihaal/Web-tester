import { useCallback, useEffect, useRef, useState } from 'react';
import { sessionsChanged } from '../../api/chatApi';
import { ApiClientError } from '../../api/client';
import { closeLiveLogin, lookAtLiveLogin, openLiveLogin, saveLiveLogin, sendLiveEvents, type LiveEvent, type LiveLoginState } from '../../api/liveLogin';

const over = (state: string) => state === 'saved' || state === 'failed' || state === 'closed';
const pause = (ms: number) => new Promise((done) => window.setTimeout(done, ms));

/** Opens a browser on the server and follows it until the login is saved or the dialog is closed. */
export function useLiveLogin(projectId: number, currentProfileId: number | null) {
  // Saving makes a login where there was none. That must not open the browser a second time.
  const [profileId] = useState(currentProfileId);
  const [live, setLive] = useState<LiveLoginState | null>(null);
  const [picture, setPicture] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const id = useRef<string | null>(null);

  useEffect(() => {
    let left = false;
    let mine: string | null = null;
    const follow = async () => {
      let now = await openLiveLogin(projectId, profileId);
      mine = now.id;
      if (left) return void closeLiveLogin(projectId, now.id).catch(() => undefined);
      id.current = now.id;
      let lost = 0;
      while (!left) {
        setLive(now);
        if (now.picture) setPicture(now.picture);
        if (over(now.state)) {
          if (now.state === 'saved') sessionsChanged();
          return;
        }
        try {
          now = await lookAtLiveLogin(projectId, now.id, now.version);
          lost = 0;
        } catch (err) {
          if (err instanceof ApiClientError && err.status < 500) throw err;
          if (++lost > 10) throw err;
          await pause(1000);
        }
      }
    };
    follow().catch((err) => {
      if (!left) setError(err instanceof Error ? err.message : 'The browser could not be opened.');
    });
    return () => {
      left = true;
      id.current = null;
      if (mine) void closeLiveLogin(projectId, mine).catch(() => undefined);
    };
  }, [projectId, profileId, attempt]);

  // One request at a time, so that letters arrive in the order they were typed.
  const waiting = useRef<LiveEvent[]>([]);
  const sending = useRef(false);
  const send = useCallback(
    async (event: LiveEvent) => {
      const last = waiting.current[waiting.current.length - 1];
      if (event.type === 'move' && last?.type === 'move') waiting.current.pop();
      waiting.current.push(event);
      if (sending.current) return;
      sending.current = true;
      try {
        while (waiting.current.length > 0 && id.current) {
          await sendLiveEvents(projectId, id.current, waiting.current.splice(0, 100));
        }
      } catch {
        // The picture shows that nothing happened; the next click tries again.
      } finally {
        waiting.current = [];
        sending.current = false;
      }
    },
    [projectId],
  );

  const save = async () => {
    try {
      if (id.current) await saveLiveLogin(projectId, id.current);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The login could not be saved.');
    }
  };
  const again = () => {
    setLive(null);
    setPicture(null);
    setError(null);
    setAttempt((n) => n + 1);
  };
  return { live, picture, error, send, save, again };
}
