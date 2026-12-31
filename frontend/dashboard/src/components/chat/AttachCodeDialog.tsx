import { useEffect, useState } from 'react';
import { getCodeOptions, uploadCode, type CodeOptions } from '../../api/codeApi';
import { fetchFromGitHub } from '../../api/projectHomeApi';
import { Button, Checkbox, ChoiceTabs, Input, Modal, Notice } from '../ui';
import { pickFile } from './pickFile';

export interface AttachedCode {
  upload_id: string;
  source_name: string;
  use_ai: boolean;
}

/** Asks before any code is sent, also whether the AI may read it. */
export function AttachCodeDialog({
  projectId,
  firstFile,
  onClose,
  onAttach,
}: {
  projectId: number;
  firstFile: File | null;
  onClose: () => void;
  /** Starts reading the code that has reached the server. An error is shown here. */
  onAttach: (code: AttachedCode) => Promise<void>;
}) {
  const [from, setFrom] = useState<'github' | 'zip'>(firstFile ? 'zip' : 'github');
  const [address, setAddress] = useState('');
  const [file, setFile] = useState(firstFile);
  const [options, setOptions] = useState<CodeOptions | null>(null);
  const [useAi, setUseAi] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getCodeOptions(projectId)
      .then(setOptions)
      .catch((err) => setError(err instanceof Error ? err.message : 'The settings could not be loaded.'));
  }, [projectId]);

  const send = async () => {
    if (from === 'zip' && file && options && file.size > options.max_upload_bytes) {
      setError(`The file is larger than ${Math.floor(options.max_upload_bytes / 1024 / 1024)} MB. Leave out folders such as node_modules.`);
      return;
    }
    setSending(true);
    setError(null);
    try {
      if (from === 'github') {
        const { upload_id, source_name } = await fetchFromGitHub(projectId, address.trim());
        await onAttach({ upload_id, source_name, use_ai: useAi });
      } else if (file) {
        const { upload_id } = await uploadCode(projectId, file);
        await onAttach({ upload_id, source_name: file.name, use_ai: useAi });
      }
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The code could not be attached.');
      setSending(false);
    }
  };

  const ready = Boolean(options) && (from === 'github' ? address.trim() !== '' : file !== null);
  return (
    <Modal
      open
      onClose={onClose}
      title="Attach code"
      description="I look for likely bugs and API endpoints. Your code is only read, never started or changed."
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={sending}>
            Cancel
          </Button>
          <Button onClick={() => void send()} disabled={!ready} loading={sending}>
            Read the Code
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        {error && <Notice tone="error">{error}</Notice>}
        <ChoiceTabs
          label="Where is the code?"
          value={from}
          onChange={setFrom}
          options={[
            { value: 'github', label: 'GitHub' },
            { value: 'zip', label: 'ZIP file' },
          ]}
        />
        {from === 'github' ? (
          <div>
            <Input label="Repository" placeholder="github.com/you/app" value={address} maxLength={500} onChange={(e) => setAddress(e.target.value)} />
            <p className="mt-1.5 text-xs text-slate-500">Public repositories only. Upload a private one as a ZIP file.</p>
          </div>
        ) : (
          <div className="flex items-center gap-3">
            <Button variant="secondary" size="sm" onClick={() => pickFile('.zip', setFile)}>
              Choose ZIP
            </Button>
            <span className="min-w-0 truncate text-slate-600">{file?.name ?? 'No file chosen'}</span>
          </div>
        )}
        {options?.ai_available && (
          <Checkbox
            label="The AI may read the code"
            description="Finds more bugs and suggests changes. Parts of the code are sent to the AI service."
            checked={useAi}
            onChange={(e) => setUseAi(e.target.checked)}
          />
        )}
        {useAi && options?.ai_may_keep_code && (
          <Notice tone="warning">
            If the main AI does not answer, a free AI model is used instead. The companies behind free models can keep what they receive.
          </Notice>
        )}
      </div>
    </Modal>
  );
}
