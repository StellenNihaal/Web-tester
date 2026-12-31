import { useState } from 'react';
import { sessionsChanged } from '../../api/chatApi';
import { updateProject, type Project, type ProjectUpdatePayload } from '../../api/projects';
import { useToast } from '../ui';

/** Saves settings of a project and says whether it worked. */
export function useSaveProject(project: Project, onProject: (project: Project) => void) {
  const { showToast } = useToast();
  const [saving, setSaving] = useState(false);
  const save = async (changes: ProjectUpdatePayload, done = 'Saved') => {
    setSaving(true);
    try {
      onProject(await updateProject(project.id, changes));
      sessionsChanged(); // the sidebar shows the name
      showToast({ title: done, variant: 'success' });
    } catch (err) {
      showToast({ title: 'Not saved', message: err instanceof Error ? err.message : 'Try again.', variant: 'error' });
    } finally {
      setSaving(false);
    }
  };
  return { saving, save };
}
