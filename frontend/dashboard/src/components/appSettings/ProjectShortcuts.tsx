import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { listProjects, type Project } from '../../api/projects';
import { SETTINGS } from '../chat/DetailsPanel';
import { SearchField } from '../chat/ListTools';
import { placeAddress } from '../chat/places';
import { SettingsBox, SettingsPage, SettingsRow } from '../settings/SettingsParts';
import { LoadingState, Notice } from '../ui';

/** The settings of a project stay with the project. This is the way to them. */
export function ProjectShortcuts() {
  const [projects, setProjects] = useState<Project[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState('');

  useEffect(() => {
    let left = false;
    listProjects()
      .then((found) => !left && setProjects([...found].sort((a, b) => a.name.localeCompare(b.name))))
      .catch((err) => !left && setError(err instanceof Error ? err.message : 'The projects could not be loaded.'));
    return () => {
      left = true;
    };
  }, []);

  if (error) return <Notice tone="error">{error}</Notice>;
  if (!projects) return <LoadingState title="Loading the projects" />;
  const wanted = search.trim().toLowerCase();
  const shown = projects.filter((p) => `${p.name} ${p.base_url}`.toLowerCase().includes(wanted));
  return (
    <SettingsPage title="Projects">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-slate-500">Addresses, logins, AI model and run behavior belong to each project.</p>
        {projects.length > 8 && <SearchField label="Search projects" value={search} onChange={setSearch} />}
      </div>
      {shown.length === 0 ? (
        <Notice>{projects.length === 0 ? 'There are no projects yet. Create one with New Project in the sidebar.' : 'No project matches your search.'}</Notice>
      ) : (
        <SettingsBox label="Projects">
          {shown.map((p) => (
            <SettingsRow key={p.id} title={p.name} text={<span className="break-all">{p.base_url}</span>}>
              <nav aria-label={`Settings of ${p.name}`} className="flex flex-wrap gap-2">
                {SETTINGS.map((s) => (
                  <Link
                    key={s.tab}
                    to={placeAddress(p.id, s.tab)}
                    className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 text-xs font-medium text-slate-700 hover:bg-slate-50 hover:text-slate-900"
                  >
                    {s.icon}
                    {s.label}
                  </Link>
                ))}
              </nav>
            </SettingsRow>
          ))}
        </SettingsBox>
      )}
    </SettingsPage>
  );
}
