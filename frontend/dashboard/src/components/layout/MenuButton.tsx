import { Menu } from 'lucide-react';
import { useLayout } from './layoutContext';

/** Brings the sidebar back. Shown only while the sidebar is out of sight. */
export function MenuButton({ className = '' }: { className?: string }) {
  const { sidebarHidden, openMenu } = useLayout();
  return (
    <button
      type="button"
      onClick={openMenu}
      aria-label="Open navigation menu"
      className={`rounded-lg p-2 text-slate-600 hover:bg-slate-100 ${sidebarHidden ? '' : 'lg:hidden'} ${className}`}
    >
      <Menu className="h-5 w-5" />
    </button>
  );
}
