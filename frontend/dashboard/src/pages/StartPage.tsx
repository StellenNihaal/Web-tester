import { useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { FileCode2, FileText, ShieldCheck } from 'lucide-react';
import { holdFiles, sessionsChanged, startSession } from '../api/chatApi';
import { Composer } from '../components/chat/Composer';
import { DOCUMENT_TYPES, pickFile } from '../components/chat/pickFile';
import { Line, Paper, StartCard } from '../components/chat/StartCards';
import { MenuButton } from '../components/layout/MenuButton';
import { ModelMenu } from '../components/settings/ModelPicker';
import { Notice } from '../components/ui';
import { ProjectHome } from './ProjectHome';

/** Where a conversation starts: about a new website, or about the project in the address (?project=ID). */
export function StartPage() {
  const [params] = useSearchParams();
  const projectId = Number(params.get('project')) || null;
  return projectId ? <ProjectHome key={projectId} projectId={projectId} /> : <NewWebsite />;
}

function NewWebsite() {
  const navigate = useNavigate();
  const [text, setText] = useState('');
  const [documents, setDocuments] = useState<File[]>([]);
  const [code, setCode] = useState<File | null>(null);
  const [model, setModel] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const begin = async () => {
    if (starting || !text.trim()) return;
    setStarting(true);
    setError(null);
    try {
      const session = await startSession(text.trim(), null, model);
      holdFiles(session.id, { documents, code });
      sessionsChanged();
      navigate(`/chat/${session.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The conversation could not be started.');
      setStarting(false);
    }
  };

  const write = (words: string) => {
    setText(words);
    document.querySelector<HTMLTextAreaElement>('textarea[aria-label="Message"]')?.focus();
  };
  const addDocument = () =>
    pickFile(DOCUMENT_TYPES, (file) => setDocuments((prev) => [...prev.filter((d) => d.name !== file.name), file]));
  const addCode = () => pickFile('.zip', setCode);

  return (
    <main className="relative flex flex-1 flex-col items-center px-4 pb-10 pt-16 sm:px-6 sm:pt-[14vh]">
      <MenuButton className="absolute left-3 top-3" />
      <div className="w-full max-w-3xl">
        <div className="mb-7 text-center">
          <span className="wt-brand-mark mx-auto mb-5 flex h-11 w-11 items-center justify-center rounded-xl bg-blue-600 text-white">
            <ShieldCheck className="h-6 w-6" />
          </span>
          <h1 className="wt-serif text-3xl font-semibold tracking-tight text-slate-900 sm:text-[2.35rem] sm:leading-tight">What should we test?</h1>
          <p className="mt-2.5 text-[15px] text-slate-500">
            Give the address of your website. The project is set up with you, and the tests are written for you.
          </p>
        </div>

        {error && (
          <Notice tone="error" className="mb-4">
            {error}
          </Notice>
        )}

        <Composer
          value={text}
          onChange={setText}
          onSend={() => void begin()}
          busy={starting}
          autoFocus
          tools={<ModelMenu value={model} onChange={setModel} compact />}
          placeholder="Paste your website's address, or say what to test"
          menu={[
            { label: 'Attach requirements (txt, md, docx)', icon: <FileText className="h-4 w-4" />, onSelect: addDocument },
            { label: 'Attach code (ZIP)', icon: <FileCode2 className="h-4 w-4" />, onSelect: addCode },
          ]}
          files={[
            ...documents.map((d) => ({ name: d.name, onRemove: () => setDocuments((prev) => prev.filter((x) => x !== d)) })),
            ...(code ? [{ name: code.name, onRemove: () => setCode(null) }] : []),
          ]}
        />

        <h2 className="mb-3 mt-8 text-sm font-medium text-slate-500">Start from what you have</h2>
        <div className="grid gap-4 sm:grid-cols-3">
          <StartCard
            title="A live website"
            hint="Reachable from this computer"
            action="Test https://"
            onClick={() => write('Test https://')}
            picture={<Paper><span className="block rounded bg-slate-100 px-1.5 py-0.5">https://</span><Line width="w-1/2" /><Line width="w-3/4" /></Paper>}
          />
          <StartCard
            title="The code"
            hint="Finds likely bugs and API endpoints"
            action="Attach ZIP"
            onClick={addCode}
            picture={<Paper><span className="block">▸ app/</span><span className="block">▸ components/</span><span className="block text-slate-400">▸ tests/</span></Paper>}
          />
          <StartCard
            title="What matters most"
            hint="Tested first"
            action="Focus on …"
            onClick={() => write('Test https://  Focus on ')}
            picture={<Paper><span className="block rounded border border-blue-300 bg-blue-50 px-1.5 py-0.5 text-blue-800">Checkout</span><span className="block px-1.5">Sign up</span><span className="block px-1.5 text-slate-400">Search</span></Paper>}
          />
        </div>
      </div>
    </main>
  );
}
