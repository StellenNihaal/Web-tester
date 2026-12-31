import { Trash2 } from 'lucide-react';

export function DeleteButton({ name, onClick }: { name: string; onClick: () => void }) {
  return (
    <button type="button" aria-label={`Delete ${name}`} title={`Delete ${name}`} onClick={onClick} className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700">
      <Trash2 className="h-3.5 w-3.5" />
    </button>
  );
}
