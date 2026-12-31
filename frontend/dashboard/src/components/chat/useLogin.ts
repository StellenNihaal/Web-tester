import { useState } from 'react';
import { sessionsChanged } from '../../api/chatApi';
import type { LoginState } from '../../api/projectHomeApi';
import { testProjectAuthProfile } from '../../api/settingsApi';
import { useToast } from '../ui';

/** Logs in to the website with the saved account, or lets a person do it in the live browser. */
export function useLogin(projectId: number, login: LoginState | null) {
  const { showToast } = useToast();
  const [working, setWorking] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [byHand, setByHand] = useState(false);

  const logIn = async () => {
    if (!login) return;
    setWorking(true);
    setProblem(null);
    try {
      const result = await testProjectAuthProfile(projectId, login.profile_id);
      if (result.success) showToast({ title: 'Logged in', message: 'Explorations and tests use this login from now on.', variant: 'success' });
      else setProblem(result.message);
      sessionsChanged();
    } catch (err) {
      setProblem(err instanceof Error ? err.message : 'The login could not be tried.');
    } finally {
      setWorking(false);
    }
  };
  const openBrowser = () => {
    setProblem(null);
    setByHand(true);
  };
  return { working, problem, logIn, byHand, openBrowser, closeBrowser: () => setByHand(false) };
}

export type Login = ReturnType<typeof useLogin>;
