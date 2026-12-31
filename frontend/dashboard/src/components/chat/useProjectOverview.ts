import { useCallback, useEffect, useState } from 'react';
import { onSessionsChanged } from '../../api/chatApi';
import { getProjectOverview, type ProjectOverview } from '../../api/projectHomeApi';

/** Counts and states of a project. Loads again when `changesWith` changes or a conversation reports news. */
export function useProjectOverview(projectId: number | null, changesWith: unknown = null) {
  const [overview, setOverview] = useState<ProjectOverview | null>(null);

  const reload = useCallback(async () => {
    if (!projectId) return;
    try {
      const next = await getProjectOverview(projectId);
      setOverview(next);
    } catch {
      // The last numbers stay; the page itself says when the server does not answer.
    }
  }, [projectId]);

  useEffect(() => {
    void reload();
  }, [reload, changesWith]);
  useEffect(() => onSessionsChanged(() => void reload()), [reload]);

  // Never the numbers of the project that was open before.
  return { overview: overview && overview.project_id === projectId ? overview : null, reload };
}
