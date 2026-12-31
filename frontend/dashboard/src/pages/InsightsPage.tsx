import { Navigate } from 'react-router-dom';
import { useSelectedProject } from '../components/testing/useSelectedProject';
import { EmptyState, LoadingState, Notice } from '../components/ui';

/** An old address: Insights is a tab of the project now. */
export function InsightsPage() {
  const { project, loading, error } = useSelectedProject();
  if (loading) return <LoadingState title="Loading Insights" />;
  if (project) return <Navigate replace to={`/?project=${project.id}&tab=insights`} />;
  return error ? <Notice tone="error">{error}</Notice> : <EmptyState title="No projects available" description="Create a project first." />;
}
