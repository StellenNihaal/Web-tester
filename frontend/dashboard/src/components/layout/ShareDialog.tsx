import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { sessionsChanged } from '../../api/chatApi';
import { addMember, listMembers, removeMember, type ProjectMember } from '../../api/projectHomeApi';
import { useAuth } from '../../auth/AuthContext';
import { Button, Input, LoadingState, Modal, Notice } from '../ui';

/** Who can use a project. Only the owner changes that; a member can leave. */
export function ShareDialog({ projectId, projectName, mayShare, onClose }: { projectId: number; projectName: string; mayShare: boolean; onClose: () => void }) {
  const { userEmail } = useAuth();
  const navigate = useNavigate();
  const [members, setMembers] = useState<ProjectMember[] | null>(null);
  const [email, setEmail] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => listMembers(projectId).then(setMembers), [projectId]);
  useEffect(() => {
    load().catch((err) => setError(err instanceof Error ? err.message : 'The list could not be loaded.'));
  }, [load]);

  const act = async (work: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await work();
      return true;
    } catch (err) {
      setError(err instanceof Error ? err.message : 'That did not work.');
      return false;
    } finally {
      setBusy(false);
    }
  };
  const add = async (e: FormEvent) => {
    e.preventDefault();
    if (!email.trim()) return;
    if (await act(() => addMember(projectId, email.trim()).then(load))) setEmail('');
  };
  const isMe = (m: ProjectMember) => m.email === userEmail?.toLowerCase();
  const remove = async (m: ProjectMember) => {
    const leaving = isMe(m);
    if (!(await act(() => removeMember(projectId, m.user_id).then(() => (leaving ? undefined : load()))))) return;
    if (!leaving) return;
    sessionsChanged();
    onClose();
    navigate('/projects');
  };

  return (
    <Modal open onClose={onClose} title={`Share ${projectName}`} description="Members can see, change and run everything in this project, also its saved logins. They cannot delete or share it.">
      <div className="space-y-4">
        {error && <Notice tone="error">{error}</Notice>}
        {mayShare && (
          <form onSubmit={(e) => void add(e)} className="flex items-end gap-2" noValidate>
            <div className="min-w-0 flex-1">
              <Input label="Email of a person with an account here" type="email" autoComplete="off" value={email} onChange={(e) => setEmail(e.target.value)} />
            </div>
            <Button type="submit" loading={busy} disabled={!email.trim()}>
              Share
            </Button>
          </form>
        )}
        {members === null ? (
          !error && <LoadingState title="Loading" />
        ) : (
          <ul aria-label="People with access" className="divide-y divide-slate-100">
            {members.map((m) => (
              <li key={m.user_id} className="flex items-center gap-3 py-2.5">
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-slate-900">{m.name || m.email}</span>
                  {m.name && <span className="block truncate text-xs text-slate-500">{m.email}</span>}
                </span>
                {m.is_owner ? (
                  <span className="text-xs text-slate-500">Owner</span>
                ) : (
                  (mayShare || isMe(m)) && (
                    <Button size="sm" variant="secondary" disabled={busy} onClick={() => void remove(m)}>
                      {isMe(m) ? 'Leave' : 'Remove'}
                    </Button>
                  )
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </Modal>
  );
}
