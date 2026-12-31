import { useState, type ReactNode } from 'react';
import { Copy, FileText, Pencil, Tag, Upload } from 'lucide-react';
import { sessionsChanged } from '../../api/chatApi';
import { describeTestFile, type TestFile } from '../../api/projectHomeApi';
import type { Project } from '../../api/projects';
import { fileSize } from '../chat/fileSize';
import { DeleteButton } from '../chat/SourceParts';
import { useSourceFiles } from '../chat/useSourceFiles';
import { Button, Input, useToast } from '../ui';
import { Scenery } from './Scenery';
import { SettingsPage } from './SettingsParts';

function Reason({ icon, title, children }: { icon: ReactNode; title: string; children: string }) {
  return (
    <div>
      <span className="inline-flex rounded-full bg-emerald-50 p-2 text-emerald-700" aria-hidden="true">
        {icon}
      </span>
      <h4 className="mt-2 text-sm font-medium text-slate-900">{title}</h4>
      <p className="mt-1 text-xs leading-relaxed text-slate-500">{children}</p>
    </div>
  );
}

/** What it is good for, as long as there is no file. */
function Introduction() {
  return (
    <>
      <Scenery>
        <div className="mx-auto max-w-sm rounded-xl border border-slate-200 bg-white p-4 text-xs shadow-lg" aria-hidden="true">
          <p className="mb-1.5 text-slate-500">Upload receipt</p>
          <div className="flex flex-col items-center gap-1.5 rounded-lg border-2 border-emerald-600 bg-slate-50 py-6 text-slate-600">
            <Upload className="h-5 w-5 text-sky-600" />
            Drag and drop a file, or browse
          </div>
          <p className="ml-auto mt-3 flex w-fit items-center gap-2 rounded-lg border border-slate-200 px-3 py-2 font-medium text-emerald-700 shadow">
            <FileText className="h-3.5 w-3.5" />
            Hotel_Invoice_March.pdf
          </p>
        </div>
      </Scenery>
      <div className="mt-5 grid grid-cols-1 gap-5 border-t border-slate-100 pt-5 sm:grid-cols-3">
        <Reason icon={<FileText className="h-4 w-4" />} title="Real files, not made-up data">
          A test uploads the document you gave, not something the agent invented.
        </Reason>
        <Reason icon={<Copy className="h-4 w-4" />} title="One pool, every test">
          Add a file once and any test in the project can use it, run after run.
        </Reason>
        <Reason icon={<Tag className="h-4 w-4" />} title="You say what each file is">
          Add a note to a file, and the agent knows what it holds and when to use it.
        </Reason>
      </div>
    </>
  );
}

function FileRow({ projectId, file, onDelete }: { projectId: number; file: TestFile; onDelete: () => void }) {
  const { showToast } = useToast();
  const [note, setNote] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const save = async () => {
    setSaving(true);
    try {
      await describeTestFile(projectId, file.name, note ?? '');
      sessionsChanged();
      setNote(null);
    } catch (err) {
      showToast({ title: 'Not saved', message: err instanceof Error ? err.message : 'Try again.', variant: 'error' });
    } finally {
      setSaving(false);
    }
  };
  return (
    <li className="py-3">
      <div className="flex items-center gap-3">
        <FileText className="h-4 w-4 shrink-0 text-slate-500" aria-hidden="true" />
        <span className="min-w-0 flex-1">
          <span className="block truncate font-medium text-slate-900">{file.name}</span>
          {note === null && (
            <button type="button" onClick={() => setNote(file.note ?? '')} className="mt-0.5 flex max-w-full items-center gap-1.5 text-left text-xs text-slate-500 hover:text-slate-900">
              <span className="truncate">{file.note || 'Add a note: what is this file?'}</span>
              <Pencil className="h-3 w-3 shrink-0" aria-hidden="true" />
            </button>
          )}
        </span>
        <span className="shrink-0 text-xs text-slate-500">{fileSize(file.size_bytes)}</span>
        <DeleteButton name={file.name} onClick={onDelete} />
      </div>
      {note !== null && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void save();
          }}
          className="mt-2 flex items-center gap-2 pl-7"
        >
          <div className="min-w-0 flex-1">
            <Input aria-label={`Note about ${file.name}`} autoFocus maxLength={200} placeholder="A hotel invoice of 120 EUR, for the expense form" value={note} onChange={(e) => setNote(e.target.value)} />
          </div>
          <Button type="submit" size="sm" loading={saving}>
            Save
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setNote(null)}>
            Cancel
          </Button>
        </form>
      )}
    </li>
  );
}

/** What tests can upload to the website. */
export function TestFiles({ project, files }: { project: Project; files: TestFile[] }) {
  const { busy, addTestFiles, deleteTestFile, windows } = useSourceFiles(project.id);
  return (
    <SettingsPage title="Test Files">
      <section aria-label="Files for tests" className="wt-card rounded-xl border border-slate-200 bg-white p-5">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0 flex-1 basis-56">
            <h3 className="text-[15px] font-medium text-slate-900">Give the agent real files to use during testing</h3>
            <p className="mt-0.5 text-xs text-slate-500">The documents and pictures your tests need to upload. Up to 20 files of 10 MB each.</p>
          </div>
          <Button loading={busy} icon={<Upload className="h-4 w-4" />} onClick={addTestFiles}>
            Add Files
          </Button>
        </div>
        {files.length === 0 ? (
          <Introduction />
        ) : (
          <ul aria-label="Files" className="divide-y divide-slate-100 border-t border-slate-100 text-sm">
            {files.map((f) => (
              <FileRow key={f.name} projectId={project.id} file={f} onDelete={() => deleteTestFile(f.name)} />
            ))}
          </ul>
        )}
      </section>
      {windows}
    </SettingsPage>
  );
}
