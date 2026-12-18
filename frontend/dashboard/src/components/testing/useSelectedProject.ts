import { useCallback, useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { listProjects, type Project } from '../../api/projects';

const SELECTED_PROJECT_KEY = 'wt_selected_project';

/** The project a testing module works on. All modules share the choice. */
export function useSelectedProject() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // The address wins, then the project last used in any module, then the first one.
  const wantedId = Number(
    searchParams.get('project') ?? window.sessionStorage.getItem(SELECTED_PROJECT_KEY),
  );
  const project = projects.find((p) => p.id === wantedId) ?? projects[0] ?? null;
  const projectId = project?.id ?? null;

  const loadProjects = useCallback(async () => {
    try {
      setProjects(await listProjects());
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load projects.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadProjects();
  }, [loadProjects]);

  useEffect(() => {
    if (projectId !== null) window.sessionStorage.setItem(SELECTED_PROJECT_KEY, String(projectId));
  }, [projectId]);

  const selectProject = (id: number) => setSearchParams({ project: String(id) }, { replace: true });

  const updateProject = (updated: Project) =>
    setProjects((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));

  return { projects, project, loading, error, selectProject, updateProject };
}
