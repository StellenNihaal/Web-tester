import { useCallback, useEffect, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import {
  ArrowLeft,
  Bug,
  Globe,
  ListChecks,
  Pencil,
  Server,
  Trash2,
} from 'lucide-react';
import { apiRequest } from '../api/client';
import {
  deleteProject,
  getProject,
  updateProject,
  type Project,
  type ProjectCreatePayload,
} from '../api/projects';
import { PageHeader } from '../components/layout/PageHeader';
import { ProjectFormModal } from '../components/projects/ProjectFormModal';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  ConfirmDialog,
  EmptyState,
  LoadingState,
  StatCard,
  useToast,
} from '../components/ui';

interface ProjectCounts {
  pages: number;
  endpoints: number;
  testCases: number;
  reports: number;
}

export function ProjectDetailPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const navigate = useNavigate();
  const { showToast } = useToast();

  const [project, setProject] = useState<Project | null>(null);
  const [counts, setCounts] = useState<ProjectCounts>({
    pages: 0,
    endpoints: 0,
    testCases: 0,
    reports: 0,
  });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [editOpen, setEditOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleteLoading, setDeleteLoading] = useState(false);

  const loadDetails = useCallback(async () => {
    const id = Number(projectId);
    if (!id) {
      setError('Invalid project ID.');
      setLoading(false);
      return;
    }

    setLoading(true);
    setError(null);
    try {
      const [proj, pages, endpoints, testCases, reports] = await Promise.all([
        getProject(id),
        apiRequest<unknown[]>(`/api/v1/projects/${id}/frontend/pages`),
        apiRequest<unknown[]>(`/api/v1/projects/${id}/backend/endpoints`),
        apiRequest<unknown[]>(`/api/v1/projects/${id}/test-cases`),
        apiRequest<unknown[]>(`/api/v1/projects/${id}/reports`),
      ]);
      setProject(proj);
      setCounts({
        pages: pages.length,
        endpoints: endpoints.length,
        testCases: testCases.length,
        reports: reports.length,
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load project details.');
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    void loadDetails();
  }, [loadDetails]);

  const handleEdit = async (payload: ProjectCreatePayload) => {
    if (!project) return;
    const updated = await updateProject(project.id, payload);
    setProject(updated);
    showToast({
      title: 'Project updated',
      message: `${updated.name} changes saved.`,
      variant: 'success',
    });
  };

  const handleDelete = async () => {
    if (!project) return;
    setDeleteLoading(true);
    try {
      await deleteProject(project.id);
      showToast({
        title: 'Project deleted',
        message: `${project.name} was removed.`,
        variant: 'info',
      });
      navigate('/projects', { replace: true });
    } catch (err) {
      showToast({
        title: 'Delete failed',
        message: err instanceof Error ? err.message : 'Unable to delete project.',
        variant: 'error',
      });
    } finally {
      setDeleteLoading(false);
    }
  };

  if (loading) {
    return <LoadingState title="Loading project details" />;
  }

  if (error || !project) {
    return (
      <>
        <PageHeader
          title="Project Details"
          actions={
            <Button
              variant="secondary"
              size="sm"
              icon={<ArrowLeft className="h-3.5 w-3.5" />}
              onClick={() => navigate('/projects')}
            >
              Back to Projects
            </Button>
          }
        />
        <EmptyState
          title="Project unavailable"
          description={error ?? 'The requested project could not be found.'}
        />
      </>
    );
  }

  return (
    <>
      <PageHeader
        title={project.name}
        description={project.base_url}
        badge={
          <Badge tone={project.target_verified ? 'green' : 'amber'}>
            {project.target_verified ? 'Verified' : 'Pending Verification'}
          </Badge>
        }
        actions={
          <>
            <Button
              variant="secondary"
              size="sm"
              icon={<ArrowLeft className="h-3.5 w-3.5" />}
              onClick={() => navigate('/projects')}
            >
              Back
            </Button>
            <Button
              variant="secondary"
              size="sm"
              icon={<Pencil className="h-3.5 w-3.5" />}
              onClick={() => setEditOpen(true)}
            >
              Edit
            </Button>
            <Button
              variant="danger"
              size="sm"
              icon={<Trash2 className="h-3.5 w-3.5" />}
              onClick={() => setDeleteOpen(true)}
            >
              Delete
            </Button>
          </>
        }
      />

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4 mb-6">
        <StatCard label="Discovered Pages" value={counts.pages} icon={<Globe className="h-4 w-4" />} />
        <StatCard label="API Endpoints" value={counts.endpoints} icon={<Server className="h-4 w-4" />} />
        <StatCard label="Test Cases" value={counts.testCases} icon={<ListChecks className="h-4 w-4" />} />
        <StatCard label="Bug Reports" value={counts.reports} icon={<Bug className="h-4 w-4" />} />
      </div>

      <Card>
        <CardHeader title="Configuration & Metadata" />
        <CardBody>
          <dl className="grid grid-cols-1 gap-4 text-sm sm:grid-cols-2">
            <div>
              <dt className="text-xs font-medium uppercase tracking-wider text-slate-500">Website URL</dt>
              <dd className="mt-1 font-mono text-slate-900">{project.base_url}</dd>
            </div>
            <div>
              <dt className="text-xs font-medium uppercase tracking-wider text-slate-500">Environment</dt>
              <dd className="mt-1">
                <Badge tone={project.environment_type === 'production' ? 'red' : 'blue'}>
                  {project.environment_type}
                </Badge>
              </dd>
            </div>
            <div>
              <dt className="text-xs font-medium uppercase tracking-wider text-slate-500">API Base URL</dt>
              <dd className="mt-1 font-mono text-slate-900">{project.api_base_url ?? '—'}</dd>
            </div>
            <div>
              <dt className="text-xs font-medium uppercase tracking-wider text-slate-500">Swagger / OpenAPI URL</dt>
              <dd className="mt-1 font-mono text-slate-900">{project.swagger_url ?? '—'}</dd>
            </div>
            <div>
              <dt className="text-xs font-medium uppercase tracking-wider text-slate-500">Allowed Domains</dt>
              <dd className="mt-1 text-slate-900">{project.allowed_domains.join(', ')}</dd>
            </div>
            <div>
              <dt className="text-xs font-medium uppercase tracking-wider text-slate-500">Created / Updated</dt>
              <dd className="mt-1 text-slate-700">
                {new Date(project.created_at).toLocaleString()} · Updated{' '}
                {new Date(project.updated_at).toLocaleString()}
              </dd>
            </div>
          </dl>
        </CardBody>
      </Card>

      <ProjectFormModal
        open={editOpen}
        onClose={() => setEditOpen(false)}
        onSubmit={handleEdit}
        initialProject={project}
      />

      <ConfirmDialog
        open={deleteOpen}
        onClose={() => setDeleteOpen(false)}
        onConfirm={() => void handleDelete()}
        title="Delete Project"
        message={`Are you sure you want to delete "${project.name}"?`}
        confirmLabel="Delete Project"
        danger
        loading={deleteLoading}
      />
    </>
  );
}
