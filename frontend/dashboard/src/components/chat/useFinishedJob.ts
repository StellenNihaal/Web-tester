import { useEffect, useState } from 'react';
import { useBackgroundJobs } from '../../context/BackgroundJobsContext';

/** The job of this project that ended last. It changes when there is something new to load. */
export function useFinishedJob(projectId: number | null): number | null {
  const { lastFinishedJob } = useBackgroundJobs();
  const [id, setId] = useState<number | null>(null);
  useEffect(() => {
    if (projectId && lastFinishedJob?.project_id === projectId) setId(lastFinishedJob.id);
  }, [projectId, lastFinishedJob]);
  return id;
}
