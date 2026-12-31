import { useState } from 'react';
import { Layers, Trash2 } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { sessionsChanged } from '../../api/chatApi';
import type { ProjectOverview } from '../../api/projectHomeApi';
import { deleteProject, type Project } from '../../api/projects';
import { projectType } from '../chat/SetupPanel';
import { Button, ConfirmDialog, Input, Textarea, useToast } from '../ui';
import { ModelPicker } from './ModelPicker';
import { SettingsBox, SettingsPage, SettingsRow } from './SettingsParts';
import { useSaveProject } from './useSaveProject';

function ExtraInstructions({ project, onProject }: { project: Project; onProject: (project: Project) => void }) {
  const { saving, save } = useSaveProject(project, onProject);
  const saved = project.extra_instructions ?? '';
  const [text, setText] = useState(saved);
  // The server hides passwords, so the field shows what was really kept.
  const [shown, setShown] = useState(saved);
  if (shown !== saved) {
    setShown(saved);
    setText(saved);
  }
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        void save({ extra_instructions: text.trim() || null });
      }}
      className="py-5"
    >
      <h3 className="text-sm font-medium text-slate-900">Extra Instructions</h3>
      <p id="extra-hint" className="mb-3 mt-0.5 text-xs leading-relaxed text-slate-500">
        Facts and rules the AI keeps in mind every time it writes tests, explains your website or answers you. To ask for one specific test, write it in the chat. Never put passwords here:
        logins belong under Environment.
      </p>
      <Textarea
        aria-label="Extra Instructions"
        aria-describedby="extra-hint"
        rows={4}
        maxLength={4000}
        placeholder="For example: test the booking pages first. Creating test data in the test account is fine. Leave the newsletter alone."
        value={text}
        onChange={(e) => setText(e.target.value)}
      />
      <div className="mt-3 flex justify-end">
        <Button type="submit" loading={saving} disabled={text.trim() === saved}>
          Save
        </Button>
      </div>
    </form>
  );
}

export function GeneralSettings({ project, overview, onProject }: { project: Project; overview: ProjectOverview | null; onProject: (project: Project) => void }) {
  const navigate = useNavigate();
  const { showToast } = useToast();
  const { saving, save } = useSaveProject(project, onProject);
  const [name, setName] = useState(project.name);
  const [asking, setAsking] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const mayDelete = overview?.may_share ?? false;
  const newName = name.trim() && name.trim() !== project.name;

  const remove = async () => {
    setDeleting(true);
    try {
      await deleteProject(project.id);
      sessionsChanged();
      navigate('/projects', { replace: true });
    } catch (err) {
      showToast({ title: 'Not deleted', message: err instanceof Error ? err.message : 'Try again.', variant: 'error' });
      setDeleting(false);
      setAsking(false);
    }
  };

  return (
    <SettingsPage title="General">
      <SettingsBox label="Project">
        <SettingsRow title="Project Name">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (newName) void save({ name: name.trim() });
            }}
            className="flex w-full items-center gap-2 sm:w-72"
          >
            <div className="relative min-w-0 flex-1">
              <Layers className="absolute left-3 top-2.5 z-10 h-4 w-4 text-slate-500" aria-hidden="true" />
              <Input aria-label="Project Name" className="pl-9" value={name} maxLength={150} onChange={(e) => setName(e.target.value)} />
            </div>
            {newName && (
              <Button type="submit" loading={saving}>
                Save Name
              </Button>
            )}
          </form>
        </SettingsRow>
        <SettingsRow title="Project Type" text="Follows from what was found: pages, an API, or both.">
          <div className="w-full sm:w-72">
            <Input aria-label="Project Type" disabled value={projectType(project, overview)} />
          </div>
        </SettingsRow>
      </SettingsBox>

      <SettingsBox label="AI Model">
        <SettingsRow
          title="AI Model"
          text="Writes the tests, explains failures and answers in the chat. A model you choose works alone: when it does not answer, no other company is asked. Knowledge search in your documents always uses Gemini."
        >
          <ModelPicker project={project} onProject={onProject} />
        </SettingsRow>
      </SettingsBox>

      <SettingsBox label="Extra Instructions">
        <ExtraInstructions project={project} onProject={onProject} />
      </SettingsBox>

      <div className="space-y-3">
        <h3 className="text-[15px] font-medium text-slate-900">Delete This Project</h3>
        <SettingsBox label="Danger Zone">
          <SettingsRow
            title="Danger Zone"
            text={mayDelete ? 'Its tests, runs, pictures, videos and conversations are deleted too. This cannot be undone.' : 'Only the owner can delete it.'}
          >
            <Button variant="danger-quiet" icon={<Trash2 className="h-4 w-4" />} disabled={!mayDelete} onClick={() => setAsking(true)}>
              Delete Project
            </Button>
          </SettingsRow>
        </SettingsBox>
      </div>
      <ConfirmDialog
        open={asking}
        onClose={() => setAsking(false)}
        onConfirm={() => void remove()}
        loading={deleting}
        danger
        title={`Delete ${project.name}?`}
        message="The tests, their results and everything the agent learned are deleted. This cannot be undone."
        confirmLabel="Delete Project"
      />
    </SettingsPage>
  );
}
