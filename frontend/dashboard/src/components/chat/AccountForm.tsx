import { useState, type FormEvent } from 'react';
import type { Project } from '../../api/projects';
import { createFrontendAuth } from '../../api/settingsApi';
import { Button, Input, MoreOptions, Notice } from '../ui';

/** A login for testing. It is saved encrypted by the server and never part of a conversation. */
export function AccountForm({ project, onSaved }: { project: Project; onSaved: () => void }) {
  const [loginUrl, setLoginUrl] = useState(project.base_url);
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [userField, setUserField] = useState('input[name="email"], input[name="username"], input[type="email"]');
  const [passwordField, setPasswordField] = useState('input[type="password"]');
  const [button, setButton] = useState('button[type="submit"], input[type="submit"]');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (!loginUrl.trim() || !username.trim() || !password) {
      setError('Fill in the login page, the username and the password.');
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await createFrontendAuth(project.id, {
        name: 'Test account',
        login_url: loginUrl.trim(),
        credentials: {
          username: username.trim(),
          password,
          username_selector: userField,
          password_selector: passwordField,
          submit_selector: button,
        },
      });
      setPassword('');
      onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The account could not be saved.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={(e) => void save(e)} className="space-y-4" noValidate>
      {error && <Notice tone="error">{error}</Notice>}
      <Input label="Address of the login page" value={loginUrl} onChange={(e) => setLoginUrl(e.target.value)} />
      <div className="grid gap-4 sm:grid-cols-2">
        <Input label="Username or email" autoComplete="off" value={username} onChange={(e) => setUsername(e.target.value)} />
        <Input label="Password" type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} />
      </div>
      <p className="text-xs text-slate-500">Use an account made for testing. It is stored encrypted and never given to the AI.</p>
      <MoreOptions label="The login page is unusual">
        <div className="space-y-3">
          <Input label="Username field (CSS selector)" value={userField} onChange={(e) => setUserField(e.target.value)} />
          <Input label="Password field (CSS selector)" value={passwordField} onChange={(e) => setPasswordField(e.target.value)} />
          <Input label="Login button (CSS selector)" value={button} onChange={(e) => setButton(e.target.value)} />
        </div>
      </MoreOptions>
      <Button type="submit" loading={saving}>
        Save Test Account
      </Button>
    </form>
  );
}
