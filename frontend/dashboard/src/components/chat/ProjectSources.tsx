import { useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { ArrowUpRight, FileCode2, FileText, Paperclip, Plus, Sparkles } from 'lucide-react';
import type { ProjectOverview } from '../../api/projectHomeApi';
import type { Project } from '../../api/projects';
import { timeAgo } from '../dateTime';
import { Button } from '../ui';
import { fileSize } from './fileSize';
import { SearchField } from './ListTools';
import { usePlaces } from './places';
import { Popover } from './Popover';
import { DeleteButton } from './SourceParts';
import { useSourceFiles } from './useSourceFiles';

function SourceCard({ title, text, empty, children }: { title: string; text: string; empty?: ReactNode; children?: ReactNode }) {
  return (
    <section aria-label={title} className="wt-card rounded-xl border border-slate-200 bg-white p-4">
      <h3 className="text-sm font-medium text-slate-900">{title}</h3>
      <p className="mt-0.5 text-sm text-slate-500">{text}</p>
      {empty ? <div className="flex flex-col items-center gap-3 py-11 text-sm text-slate-500">{empty}</div> : <ul className="mt-3 divide-y divide-slate-100">{children}</ul>}
    </section>
  );
}

const rowClass = 'flex items-center gap-3 py-2.5 text-sm';
const nameClass = 'min-w-0 flex-1 truncate text-left font-medium text-slate-900 hover:underline';
const metaClass = 'shrink-0 text-xs text-slate-500';

export interface ProjectSourcesProps {
  project: Project;
  overview: ProjectOverview | null;
  busy: boolean;
  onPlan: () => void;
  onAttachCode: () => void;
  onAttachDocument: () => void;
}

/** What the agent reads: the code and the documents. Files for upload tests show when there are some. */
export function ProjectSources({ project, overview, busy, onPlan, onAttachCode, onAttachDocument }: ProjectSourcesProps) {
  const files = useSourceFiles(project.id);
  const place = usePlaces(project.id);
  const [search, setSearch] = useState('');
  const words = search.trim().toLowerCase();
  const found = (name: string) => name.toLowerCase().includes(words);
  const code = overview?.code_source ?? null;
  const documents = (overview?.documents ?? []).filter((d) => d.kind === 'requirement');
  const testFiles = overview?.test_files ?? [];
  const nothing = <li className="py-4 text-center text-sm text-slate-500">Nothing here has this in its name.</li>;

  const kinds = [
    { label: 'Code', hint: 'A GitHub repository or a ZIP file', icon: <FileCode2 className="h-4 w-4" />, onSelect: onAttachCode },
    { label: 'Document', hint: 'Requirements or specs: txt, md or docx', icon: <FileText className="h-4 w-4" />, onSelect: onAttachDocument },
    { label: 'File for upload tests', hint: 'Tests can upload it, like a profile photo', icon: <Paperclip className="h-4 w-4" />, onSelect: files.addTestFile },
  ];

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-2">
        <SearchField label="Search Sources" value={search} onChange={setSearch} />
        <div className="ml-auto flex items-center gap-2">
          <Button variant="secondary" icon={<Sparkles className="h-4 w-4" />} disabled={busy} onClick={onPlan}>
            Plan Tests
          </Button>
          <Popover
            width={288}
            trigger={(props) => (
              <Button icon={<Plus className="h-4 w-4" />} loading={files.busy} {...props}>
                Add Source
              </Button>
            )}
          >
            {(close) => (
              <ul aria-label="Kinds of sources">
                {kinds.map((k) => (
                  <li key={k.label}>
                    <button
                      type="button"
                      onClick={() => {
                        close();
                        k.onSelect();
                      }}
                      className="flex w-full items-start gap-3 rounded-lg px-3 py-2 text-left hover:bg-slate-100"
                    >
                      <span className="mt-0.5 text-slate-600">{k.icon}</span>
                      <span>
                        <span className="block text-sm font-medium text-slate-900">{k.label}</span>
                        <span className="block text-xs text-slate-500">{k.hint}</span>
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </Popover>
        </div>
      </div>

      <SourceCard
        title="Code"
        text="Repos the agent reads when it writes your tests."
        empty={
          overview && !code ? (
            <>
              No code connected yet
              <Button size="sm" variant="secondary" icon={<Plus className="h-4 w-4" />} onClick={onAttachCode}>
                Connect
                <ArrowUpRight className="h-4 w-4" aria-hidden="true" />
              </Button>
            </>
          ) : undefined
        }
      >
        {code &&
          (found(code) ? (
            <li className={rowClass}>
              <FileCode2 className="h-4 w-4 shrink-0 text-slate-500" aria-hidden="true" />
              <Link className={nameClass} to={place('code')}>
                {code}
              </Link>
              <Button size="sm" variant="secondary" onClick={onAttachCode}>
                Update
              </Button>
            </li>
          ) : (
            nothing
          ))}
      </SourceCard>

      <SourceCard
        title="Documents"
        text="Product docs the agent reads, like PRDs and specs."
        empty={
          overview && documents.length === 0 ? (
            <>
              No documents connected yet
              <Button size="sm" variant="secondary" icon={<Plus className="h-4 w-4" />} onClick={onAttachDocument}>
                Upload Document
              </Button>
            </>
          ) : undefined
        }
      >
        {documents.filter((d) => found(d.name)).map((d) => (
          <li key={d.id} className={rowClass}>
            <FileText className="h-4 w-4 shrink-0 text-slate-500" aria-hidden="true" />
            <button type="button" className={nameClass} onClick={() => files.read(d)}>
              {d.name}
            </button>
            {d.cut && <span className={metaClass}>first part only</span>}
            <span className={metaClass}>{timeAgo(d.created_at)}</span>
            <DeleteButton name={d.name} onClick={() => files.deleteDocument(d)} />
          </li>
        ))}
        {documents.length > 0 && !documents.some((d) => found(d.name)) && nothing}
      </SourceCard>

      {testFiles.length > 0 && (
        <SourceCard title="Files for upload tests" text="Tests can upload these to the website.">
          {testFiles.filter((f) => found(f.name)).map((f) => (
            <li key={f.name} className={rowClass}>
              <Paperclip className="h-4 w-4 shrink-0 text-slate-500" aria-hidden="true" />
              <span className="min-w-0 flex-1 truncate text-slate-900">{f.name}</span>
              <span className={metaClass}>{fileSize(f.size_bytes)}</span>
              <DeleteButton name={f.name} onClick={() => files.deleteTestFile(f.name)} />
            </li>
          ))}
          {!testFiles.some((f) => found(f.name)) && nothing}
        </SourceCard>
      )}
      {files.windows}
    </div>
  );
}
