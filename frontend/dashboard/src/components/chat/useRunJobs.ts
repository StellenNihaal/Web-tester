import type { ChatSession } from '../../api/chatApi';
import type { BackgroundJob } from '../../api/jobsApi';
import { useBackgroundJobs } from '../../context/BackgroundJobsContext';

/** The jobs of the conversation; outside one, those of the project that are going on. */
export function useRunJobs(session: ChatSession | null, projectId: number | null | undefined): BackgroundJob[] {
  const { activeJobs } = useBackgroundJobs();
  return session?.jobs ?? activeJobs.filter((j) => j.project_id === projectId);
}
