import { useEffect, useState } from 'react';
import { ChevronDown, CircleCheck } from 'lucide-react';
import { listAIModels, type AIModel, type AIModels } from '../../api/aiModels';
import type { Project } from '../../api/projects';
import { Popover } from '../chat/Popover';
import { ProviderLogo } from './ProviderLogo';
import { useSaveProject } from './useSaveProject';

export interface ModelMenuProps {
  /** Null: automatic. */
  value: string | null;
  onChange: (id: string | null, label: string) => void;
  saving?: boolean;
  /** Small, for the message field. */
  compact?: boolean;
}

const badge = 'ml-auto shrink-0 rounded-md px-2 py-0.5 text-xs font-medium';

/** The AI models of the server, grouped by company. */
export function ModelMenu({ value, onChange, saving = false, compact = false }: ModelMenuProps) {
  const [offer, setOffer] = useState<AIModels | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let left = false;
    listAIModels()
      .then((found) => !left && setOffer(found))
      .catch(() => !left && setFailed(true));
    return () => {
      left = true;
    };
  }, []);

  const current = offer?.models.find((m) => m.id === value);
  // A model that is not offered any more keeps its id as the name, so that it can be replaced.
  const name = value === null ? 'Automatic' : (current?.label ?? value.replace(/^\w+:/, ''));
  const providers = [...new Set(offer?.models.map((m) => m.provider))];

  const option = (model: AIModel | null, close: () => void) => {
    const id = model?.id ?? null;
    const label = model?.label ?? 'Automatic';
    const available = model?.available ?? true;
    const order = offer?.automatic.length ? `Asks ${offer.automatic.join(', then ')}` : undefined;
    return (
      <button
        key={id ?? 'automatic'}
        type="button"
        role="menuitemradio"
        aria-checked={id === value}
        disabled={!available || saving}
        title={model ? model.hint || undefined : order}
        onClick={() => {
          close();
          if (id !== value) onChange(id, label);
        }}
        className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-sm text-slate-900 hover:bg-slate-100 disabled:cursor-not-allowed disabled:text-slate-400 disabled:hover:bg-transparent"
      >
        <span className={`flex min-w-0 items-center gap-2.5 ${available ? '' : 'opacity-60 grayscale'}`}>
          <ProviderLogo provider={model?.provider} className="h-4 w-4 shrink-0" />
          <span className="truncate">{label}</span>
        </span>
        {!available && <span className={`${badge} bg-slate-100 text-slate-500`}>Needs key</span>}
        {available && model?.free && <span className={`${badge} border border-emerald-600 text-slate-700`}>Free</span>}
        {id === value && <CircleCheck className={`h-4 w-4 shrink-0 fill-slate-900 text-white ${model?.free ? '' : 'ml-auto'}`} aria-hidden="true" />}
      </button>
    );
  };

  return (
    <Popover
      width={compact ? 264 : 288}
      above={compact}
      trigger={(props) => (
        <button
          {...props}
          type="button"
          aria-haspopup="menu"
          aria-label={`AI model: ${name}`}
          title="Switch the AI model"
          disabled={saving}
          className={
            compact
              ? 'flex max-w-48 items-center gap-1.5 rounded-lg bg-slate-100 px-2 py-1 text-xs text-slate-700 hover:bg-slate-200 disabled:opacity-60'
              : 'flex h-9 w-72 max-w-full items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 text-sm text-slate-900 hover:bg-slate-50 disabled:opacity-60'
          }
        >
          <ProviderLogo provider={current?.provider} className="h-3.5 w-3.5 shrink-0" />
          <span className="truncate">{name}</span>
          <ChevronDown className={`h-3.5 w-3.5 shrink-0 ${compact ? '' : 'ml-auto'}`} aria-hidden="true" />
        </button>
      )}
    >
      {(close) => (
        <div role="menu" aria-label="AI model">
          {option(null, close)}
          {failed && <p className="px-2.5 py-2 text-xs text-slate-500">The list of models could not be loaded. Open the page again.</p>}
          {providers.map((provider) => {
            const models = offer?.models.filter((m) => m.provider === provider) ?? [];
            return (
              <div key={provider} role="group" aria-label={provider} className="mt-1 border-t border-slate-100 pt-1">
                <p className="px-2.5 pb-1 pt-1.5 text-xs text-slate-500">{provider}</p>
                {models.map((m) => option(m, close))}
                {models.some((m) => m.free && m.available) && <p className="px-2.5 pb-1.5 text-xs leading-snug text-slate-500">Free models may keep your data for training.</p>}
              </div>
            );
          })}
        </div>
      )}
    </Popover>
  );
}

/** Which AI model works for the project. */
export function ModelPicker({ project, onProject, compact }: { project: Project; onProject: (project: Project) => void; compact?: boolean }) {
  const { saving, save } = useSaveProject(project, onProject);
  return <ModelMenu value={project.ai_model ?? null} saving={saving} compact={compact} onChange={(id, label) => void save({ ai_model: id }, `AI model: ${label}`)} />;
}
