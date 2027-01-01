import type { ReactNode } from 'react';
import { Activity, FolderCog, Palette, Sparkles, User } from 'lucide-react';
import { useSearchParams } from 'react-router-dom';
import { AccountSettings } from '../components/appSettings/AccountSettings';
import { AppearanceSettings } from '../components/appSettings/AppearanceSettings';
import { ModelOverview } from '../components/appSettings/ModelOverview';
import { ProjectShortcuts } from '../components/appSettings/ProjectShortcuts';
import { SystemStatus } from '../components/appSettings/SystemStatus';
import { PageHeader } from '../components/layout/PageHeader';
import { Button } from '../components/ui';

const icon = 'h-3.5 w-3.5';
/** What holds for the whole app. The settings of a project are tabs of the project. */
const SECTIONS: { name: string; label: string; icon: ReactNode; page: ReactNode }[] = [
  { name: 'account', label: 'Account', icon: <User className={icon} />, page: <AccountSettings /> },
  { name: 'appearance', label: 'Appearance', icon: <Palette className={icon} />, page: <AppearanceSettings /> },
  { name: 'models', label: 'AI Models', icon: <Sparkles className={icon} />, page: <ModelOverview /> },
  { name: 'projects', label: 'Projects', icon: <FolderCog className={icon} />, page: <ProjectShortcuts /> },
  { name: 'status', label: 'System Status', icon: <Activity className={icon} />, page: <SystemStatus /> },
];

export function SettingsPage() {
  const [params, setParams] = useSearchParams();
  const open = SECTIONS.find((s) => s.name === params.get('section')) ?? SECTIONS[0];
  const show = (name: string) => {
    const next = new URLSearchParams(params); // keeps the project that the sidebar shows
    next.set('section', name);
    setParams(next, { replace: true });
  };
  return (
    <>
      <PageHeader title="Settings" description="Your account, the look of the app, and what it is connected to." />
      <nav aria-label="Settings sections" className="mb-6 flex flex-wrap gap-2">
        {SECTIONS.map((s) => (
          <Button key={s.name} size="sm" variant={s === open ? 'primary' : 'secondary'} aria-current={s === open ? 'page' : undefined} icon={s.icon} onClick={() => show(s.name)}>
            {s.label}
          </Button>
        ))}
      </nav>
      {open.page}
    </>
  );
}
