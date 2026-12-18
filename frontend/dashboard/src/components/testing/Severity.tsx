import { ChevronDown, ChevronsUp, ChevronUp, Equal, type LucideIcon } from 'lucide-react';

const LOOK: Record<string, { label: string; icon: LucideIcon; iconStyle: string; text: string }> = {
  critical: { label: 'Critical', icon: ChevronsUp, iconStyle: 'bg-red-100 text-red-700', text: 'text-red-700' },
  high: { label: 'High', icon: ChevronUp, iconStyle: 'bg-orange-100 text-orange-700', text: 'text-orange-700' },
  medium: { label: 'Medium', icon: Equal, iconStyle: 'bg-blue-50 text-blue-700', text: 'text-slate-700' },
  low: { label: 'Low', icon: ChevronDown, iconStyle: 'bg-slate-100 text-slate-500', text: 'text-slate-500' },
};

/** How bad it is when the test fails. */
export function Severity({ level }: { level: string | null | undefined }) {
  const look = LOOK[level ?? ''];
  if (!look) return <span className="text-xs text-slate-500">{level || '—'}</span>;
  const Icon = look.icon;
  return (
    <span className={`inline-flex items-center gap-1.5 whitespace-nowrap text-xs font-semibold ${look.text}`}>
      <span className={`flex h-5 w-5 items-center justify-center rounded ${look.iconStyle}`}>
        <Icon className="h-3.5 w-3.5" strokeWidth={2.5} aria-hidden="true" />
      </span>
      {look.label}
    </span>
  );
}
