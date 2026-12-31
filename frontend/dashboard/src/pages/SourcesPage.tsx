import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { attachCode, inNewSession, sendMessage, sessionsChanged } from '../api/chatApi';
import { addProjectDocument } from '../api/projectHomeApi';
import { AttachCodeDialog } from '../components/chat/AttachCodeDialog';
import { DOCUMENT_TYPES, pickFile } from '../components/chat/pickFile';
import { ProjectSources } from '../components/chat/ProjectSources';
import { useProjectOverview } from '../components/chat/useProjectOverview';
import { PageHeader } from '../components/layout/PageHeader';
import { ProjectPicker } from '../components/testing/ProjectPicker';
import { useSelectedProject } from '../components/testing/useSelectedProject';
import { EmptyState, LoadingState, Notice, useToast } from '../components/ui';

/** What the agent reads: the code, the documents and the files for upload tests. */
export function SourcesPage() {
  const { projects, project, loading, error, selectProject } = useSelectedProject();
  const { overview } = useProjectOverview(project?.id ?? null);
  const { showToast } = useToast();
  const navigate = useNavigate();
  const [codeOpen, setCodeOpen] = useState(false);
  const [busy, setBusy] = useState(false);

  if (loading) return <LoadingState title="Loading Sources" />;

  const addDocument = (projectId: number) =>
    pickFile(DOCUMENT_TYPES, (file) => {
      addProjectDocument(projectId, file)
        .then((d) => {
          showToast({ title: 'Attached', message: `${d.name} is used for every test written from now on.`, variant: 'success' });
          sessionsChanged();
        })
        .catch((err) =>
          showToast({ title: 'The document could not be attached', message: err instanceof Error ? err.message : 'Try again.', variant: 'error' }),
        );
    });

  const plan = async (projectId: number) => {
    setBusy(true);
    try {
      navigate(`/chat/${await inNewSession(projectId, (id) => sendMessage(id, '/plan'))}`);
    } catch (err) {
      showToast({ title: 'The tests could not be planned', message: err instanceof Error ? err.message : 'Try again.', variant: 'error' });
      setBusy(false);
    }
  };

  return (
    <>
      <PageHeader
        title="Sources"
        description="What the agent reads to understand your app. Better sources make better tests."
        actions={project && <ProjectPicker projects={projects} project={project} onSelect={selectProject} />}
      />
      {error && <Notice tone="error">{error}</Notice>}
      {project ? (
        <div key={project.id} className="max-w-4xl">
          <ProjectSources project={project} overview={overview} busy={busy} onPlan={() => void plan(project.id)} onAttachCode={() => setCodeOpen(true)} onAttachDocument={() => addDocument(project.id)} />
        </div>
      ) : (
        !error && <EmptyState title="No projects available" description="Create a project first." />
      )}
      {codeOpen && project && (
        <AttachCodeDialog
          projectId={project.id}
          firstFile={null}
          onClose={() => setCodeOpen(false)}
          onAttach={async (code) => {
            navigate(`/chat/${await inNewSession(project.id, (id) => attachCode(id, code))}`);
          }}
        />
      )}
    </>
  );
}
