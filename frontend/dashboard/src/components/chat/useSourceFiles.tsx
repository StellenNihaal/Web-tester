import { useEffect, useState } from 'react';
import { sessionsChanged } from '../../api/chatApi';
import { addTestFile, deleteProjectDocument, deleteTestFile, getProjectDocument, type ProjectDocument } from '../../api/projectHomeApi';
import { ConfirmDialog, LoadingState, Modal, Notice, useToast } from '../ui';
import { pickFile, pickFiles } from './pickFile';

const message = (err: unknown, fallback: string) => (err instanceof Error ? err.message : fallback);

function DocumentWindow({ projectId, document, onClose }: { projectId: number; document: ProjectDocument; onClose: () => void }) {
  const [text, setText] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    getProjectDocument(projectId, document.id)
      .then((d) => setText(d.text))
      .catch((err) => setError(message(err, 'The document could not be opened.')));
  }, [projectId, document.id]);
  return (
    <Modal open onClose={onClose} title={document.name} maxWidthClass="max-w-2xl" description={document.cut ? 'Only the first part was kept.' : undefined}>
      {error ? <Notice tone="error">{error}</Notice> : text === null ? <LoadingState title="Opening" /> : <p className="whitespace-pre-line break-words leading-relaxed">{text}</p>}
    </Modal>
  );
}

/** Reading and deleting the documents and test files of a project. `windows` must be on the page. */
export function useSourceFiles(projectId: number) {
  const { showToast } = useToast();
  const [reading, setReading] = useState<ProjectDocument | null>(null);
  const [deleting, setDeleting] = useState<{ name: string; run: () => Promise<void> } | null>(null);
  const [busy, setBusy] = useState(false);

  const carryOut = async (work: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await work();
      sessionsChanged();
    } catch (err) {
      showToast({ title: 'That did not work', message: message(err, 'Try again.'), variant: 'error' });
    } finally {
      setBusy(false);
    }
  };

  return {
    busy,
    read: setReading,
    addTestFile: () => pickFile('', (file) => void carryOut(() => addTestFile(projectId, file))),
    addTestFiles: () =>
      pickFiles((files) =>
        void carryOut(async () => {
          try {
            for (const file of files) await addTestFile(projectId, file);
          } finally {
            sessionsChanged(); // also when a later one was refused
          }
        }),
      ),
    deleteDocument: (d: ProjectDocument) => setDeleting({ name: d.name, run: () => deleteProjectDocument(projectId, d.id) }),
    deleteTestFile: (name: string) => setDeleting({ name, run: () => deleteTestFile(projectId, name) }),
    windows: (
      <>
        {reading && <DocumentWindow projectId={projectId} document={reading} onClose={() => setReading(null)} />}
        <ConfirmDialog
          open={deleting !== null}
          onClose={() => setDeleting(null)}
          onConfirm={() => {
            if (deleting) void carryOut(deleting.run).then(() => setDeleting(null));
          }}
          loading={busy}
          danger
          title={`Delete ${deleting?.name ?? 'this file'}?`}
          message="Tests written from now on do not use it. Tests that exist stay as they are."
          confirmLabel="Delete"
        />
      </>
    ),
  };
}
