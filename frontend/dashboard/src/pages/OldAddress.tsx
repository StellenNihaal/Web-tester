import { useEffect, useState } from 'react';
import { Link, Navigate, useLocation } from 'react-router-dom';
import { getTestCaseById } from '../api/approvals';
import { getRunById } from '../api/executions';
import { getReportById } from '../api/reportsApi';
import type { DetailsTab } from '../components/chat/DetailsPanel';
import { placeAddress, type PlaceIds } from '../components/chat/places';
import { useSelectedProject } from '../components/testing/useSelectedProject';
import { Button, EmptyState, LoadingState } from '../components/ui';

interface Found {
  tab: DetailsTab;
  ids?: PlaceIds;
  projectId?: number;
}

/** Where a page of the former testing modules is now; null for an address that never existed. */
export function newPlace(pathname: string): Found | null {
  const [first, ...more] = pathname.split('/').filter(Boolean);
  const inModule = first === 'frontend-testing' || first === 'backend-testing';
  const [step, last] = inModule ? more : [first, more[0]];
  const id = Number(last) || null;
  switch (step) {
    case undefined:
      return { tab: first === 'backend-testing' ? 'api' : 'website' };
    case 'test-cases':
      return id ? { tab: 'case', ids: { test: id } } : { tab: 'tests' };
    case 'approvals':
      return { tab: 'tests' };
    case 'execution':
    case 'executions':
      return { tab: 'runs', ids: { run: id } };
    case 'execution-reports':
      return id ? { tab: 'report', ids: { run: id } } : { tab: 'runs' };
    case 'reports':
      // In a module these were the reports of the runs, outside of one the bugs.
      if (!inModule) return { tab: 'bugs', ids: { bug: id } };
      return id ? { tab: 'report', ids: { run: id } } : { tab: 'runs' };
    case 'bugs':
      return { tab: 'bugs', ids: { bug: id } };
    case 'projects':
      return id ? { tab: 'general', projectId: id } : null;
    case 'code-analysis':
      return { tab: 'code' };
    case 'seo-testing':
      return { tab: 'seo' };
    case 'sources':
    case 'insights':
      return { tab: step };
    default:
      return null;
  }
}

/** The project that a run, a test or a bug belongs to. */
async function projectOf({ run, test, bug }: PlaceIds): Promise<number | null> {
  if (run) return (await getRunById(run)).project_id;
  if (test) return (await getTestCaseById(test)).project_id;
  if (bug) return (await getReportById(bug)).project_id;
  return null;
}

/** Leads bookmarks and links of the former testing modules to the same thing in the project. */
export function OldAddress() {
  const { pathname, search } = useLocation();
  const place = newPlace(pathname);
  if (!place) return <EmptyState title="This page does not exist" description="The address may be mistyped." />;
  const projectId = place.projectId ?? (Number(new URLSearchParams(search).get('project')) || null);
  if (projectId) return <Navigate to={placeAddress(projectId, place.tab, place.ids)} replace />;
  return <WithoutProject key={pathname} place={place} />;
}

/** The address does not say which project it is about: the record does, or the project used last. */
function WithoutProject({ place }: { place: Found }) {
  const { project, loading } = useSelectedProject();
  const { run, test, bug } = place.ids ?? {};
  const named = Boolean(run || test || bug);
  const [owner, setOwner] = useState<number | null | undefined>(named ? undefined : null);
  useEffect(() => {
    if (!named) return;
    let left = false;
    projectOf({ run, test, bug })
      .then((id) => !left && setOwner(id))
      .catch(() => !left && setOwner(null));
    return () => {
      left = true;
    };
  }, [named, run, test, bug]);

  if (owner) return <Navigate to={placeAddress(owner, place.tab, place.ids)} replace />;
  if (owner === undefined || loading) return <LoadingState title="Opening the page" />;
  if (named) return <EmptyState title="This is not there any more" description="It was deleted, or you may not open its project." />;
  if (project) return <Navigate to={placeAddress(project.id, place.tab)} replace />;
  return (
    <EmptyState
      title="No project yet"
      description="Create a project first."
      action={
        <Link to="/">
          <Button>New Project</Button>
        </Link>
      }
    />
  );
}
