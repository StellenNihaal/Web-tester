import { Menu } from 'lucide-react';
import { useLayout } from './layoutContext';

/** Opens the sidebar on small screens. Wide ones always show it, whole or as icons. */
export function MenuButton({ className = '' }: { className?: string }) {
  const { openMenu } = useLayout();
  return (
    <button
      type="button"
      onClick={openMenu}
      aria-label="Open navigation menu"
      className={`rounded-lg p-2 text-slate-600 hover:bg-slate-100 lg:hidden ${className}`}
    >
      <Menu className="h-5 w-5" />
    </button>
  );
}
