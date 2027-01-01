import { useEffect, useState, type FormEvent } from 'react';
import { LogOut } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { changeName, changePassword } from '../../api/account';
import { useAuth } from '../../auth/AuthContext';
import { SettingsBox, SettingsCard, SettingsPage, SettingsRow } from '../settings/SettingsParts';
import { Button, Input, Notice, useToast } from '../ui';

const reason = (err: unknown) => (err instanceof Error ? err.message : 'Try again.');

function PasswordForm({ email }: { email: string }) {
  const { showToast } = useToast();
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [again, setAgain] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (next.length < 8) return setError('The new password needs at least 8 characters.');
    if (next !== again) return setError('The two new passwords are not the same.');
    setError(null);
    setSaving(true);
    try {
      await changePassword(current, next);
      setCurrent('');
      setNext('');
      setAgain('');
      showToast({ title: 'Password changed', message: 'Other devices are signed out.', variant: 'success' });
    } catch (err) {
      setError(reason(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={(e) => void submit(e)} noValidate className="space-y-4">
      {/* Tells a password manager whose password this is. */}
      <input type="text" autoComplete="username" value={email} readOnly hidden />
      {error && <Notice tone="error">{error}</Notice>}
      <div className="grid gap-4 md:grid-cols-3">
        <Input label="Current Password" type="password" autoComplete="current-password" maxLength={128} value={current} onChange={(e) => setCurrent(e.target.value)} />
        <Input label="New Password" type="password" autoComplete="new-password" maxLength={128} hint="At least 8 characters" value={next} onChange={(e) => setNext(e.target.value)} />
        <Input label="Repeat New Password" type="password" autoComplete="new-password" maxLength={128} value={again} onChange={(e) => setAgain(e.target.value)} />
      </div>
      <div className="flex justify-end">
        <Button type="submit" loading={saving} disabled={!current || !next || !again}>
          Change Password
        </Button>
      </div>
    </form>
  );
}

export function AccountSettings() {
  const { userEmail, fullName, setFullName, logout } = useAuth();
  const navigate = useNavigate();
  const { showToast } = useToast();
  const [name, setName] = useState(fullName ?? '');
  const [saving, setSaving] = useState(false);
  useEffect(() => setName(fullName ?? ''), [fullName]); // it arrives after the page
  const changed = name.trim() !== '' && name.trim() !== fullName;

  const saveName = async (e: FormEvent) => {
    e.preventDefault();
    if (!changed) return;
    setSaving(true);
    try {
      setFullName((await changeName(name.trim())).full_name);
      showToast({ title: 'Name saved', variant: 'success' });
    } catch (err) {
      showToast({ title: 'Not saved', message: reason(err), variant: 'error' });
    } finally {
      setSaving(false);
    }
  };

  return (
    <SettingsPage title="Account">
      <SettingsBox label="Profile">
        <SettingsRow title="Name" text="Shown in the sidebar and to people you share projects with.">
          <form onSubmit={(e) => void saveName(e)} className="flex w-full items-center gap-2 sm:w-80">
            <div className="min-w-0 flex-1">
              <Input aria-label="Name" autoComplete="name" maxLength={150} value={name} onChange={(e) => setName(e.target.value)} />
            </div>
            {changed && (
              <Button type="submit" loading={saving}>
                Save Name
              </Button>
            )}
          </form>
        </SettingsRow>
        <SettingsRow title="Email" text="You sign in with it. It cannot be changed here.">
          <p className="min-w-0 break-all text-sm text-slate-700 sm:w-80">{userEmail}</p>
        </SettingsRow>
      </SettingsBox>

      <SettingsCard title="Password" text="A new password signs out your other devices. You stay signed in here.">
        <PasswordForm email={userEmail ?? ''} />
      </SettingsCard>

      <SettingsBox label="Sign Out">
        <SettingsRow title="Sign Out" text="Ends your session in this browser. Tests that are running go on.">
          <Button
            variant="secondary"
            icon={<LogOut className="h-4 w-4" />}
            onClick={() => {
              logout();
              navigate('/login', { replace: true });
            }}
          >
            Sign Out
          </Button>
        </SettingsRow>
      </SettingsBox>
    </SettingsPage>
  );
}
