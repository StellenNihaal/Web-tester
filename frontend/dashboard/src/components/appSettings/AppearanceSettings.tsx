import { CircleCheck } from 'lucide-react';
import { THEMES, useTheme, type ThemeName } from '../../theme';
import { SettingsCard, SettingsPage } from '../settings/SettingsParts';

/** Sidebar, page and button colour of each look, for the small picture. */
const COLORS: Record<ThemeName, [string, string, string]> = {
  studio: ['#141414', '#fbfbf9', '#1b1b1a'],
  soft: ['#ffffff', '#f6f6f3', '#1f2937'],
  glass: ['#dcd8fb', '#f1f0fe', '#5b47e6'],
  indigo: ['#1e1b4b', '#f8f7ff', '#7c3aed'],
  classic: ['#0f172a', '#f8fafc', '#2563eb'],
};

export function AppearanceSettings() {
  const [theme, setTheme] = useTheme();
  return (
    <SettingsPage title="Appearance">
      <SettingsCard title="Look" text="Only colours and shapes change. Saved in this browser.">
        <div role="radiogroup" aria-label="Look" className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
          {THEMES.map(({ name, label }) => {
            const [side, page, button] = COLORS[name];
            const chosen = name === theme;
            return (
              <label
                key={name}
                className={`cursor-pointer rounded-xl border p-2 focus-within:ring-2 focus-within:ring-slate-400 ${chosen ? 'border-slate-900' : 'border-slate-200 hover:border-slate-400'}`}
              >
                <input type="radio" name="look" value={name} checked={chosen} onChange={() => setTheme(name)} className="sr-only" />
                <span aria-hidden="true" className="flex h-20 overflow-hidden rounded-lg border border-slate-200" style={{ background: page }}>
                  <span className="w-1/4" style={{ background: side }} />
                  <span className="flex flex-1 flex-col gap-1.5 p-2.5">
                    <span className="h-1.5 w-3/4 rounded-full bg-black/25" />
                    <span className="h-1.5 w-1/2 rounded-full bg-black/10" />
                    <span className="mt-auto h-3 w-8 self-end rounded" style={{ background: button }} />
                  </span>
                </span>
                <span className="flex items-center justify-between px-1 pb-0.5 pt-2 text-sm text-slate-900">
                  {label}
                  {chosen && <CircleCheck className="h-4 w-4" aria-hidden="true" />}
                </span>
              </label>
            );
          })}
        </div>
      </SettingsCard>
    </SettingsPage>
  );
}
