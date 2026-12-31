import { useCallback, useEffect, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import {
  ArrowLeft,
  ArrowRight,
  Globe,
  Pencil,
  Search,
  Server,
  Trash2,
  FileCode2,
} from 'lucide-react';
import { apiRequest } from '../api/client';
import {
  deleteProject,
  getProject,
  updateProject,
  type Project,
  type ProjectCreatePayload,
} from '../api/projects';
import { formatDateTime } from '../components/dateTime';
import { PageHeader } from '../components/layout/PageHeader';
import { statusLabel } from '../components/testing/grouping';
import { testingPath } from '../components/testing/testingPaths';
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
  StatStrip,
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
              variant="danger-quiet"
              size="sm"
              icon={<Trash2 className="h-3.5 w-3.5" />}
              onClick={() => setDeleteOpen(true)}
            >
              Delete
            </Button>
          </>
        }
      />

      <div className="mb-5 grid grid-cols-1 gap-5 sm:grid-cols-2 xl:grid-cols-4">
        {[
          {
            path: testingPath('frontend', 'setup', { projectId: project.id }),
            title: 'Frontend Testing',
            text: 'Crawl the website and test its pages in a real browser.',
            found: `${counts.pages} page(s) found`,
            icon: <Globe className="h-5 w-5" />,
          },
          {
            path: testingPath('backend', 'setup', { projectId: project.id }),
            title: 'Backend Testing',
            text: 'Import the API and test its answers.',
            found: `${counts.endpoints} endpoint(s) found`,
            icon: <Server className="h-5 w-5" />,
          },
          {
            path: `/code-analysis?project=${project.id}`,
            title: 'Code Analysis',
            text: 'Read the source code, find likely bugs and write API tests from it.',
            found: 'Needs the code as a ZIP file',
            icon: <FileCode2 className="h-5 w-5" />,
          },
          {
            path: `/seo-testing?project=${project.id}`,
            title: 'SEO Testing',
            text: 'Check whether Google can find and show the pages.',
            found: 'Uses the pages of a crawl',
            icon: <Search className="h-5 w-5" />,
          },
        ].map((item) => (
          <Card key={item.title}>
            <CardBody className="flex flex-wrap items-center gap-4">
              <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-blue-50 text-blue-600">
                {item.icon}
              </span>
              <div className="min-w-40 flex-1">
                <h2 className="text-base font-semibold text-slate-900">{item.title}</h2>
                <p className="text-xs text-slate-500">{item.text}</p>
                <p className="mt-1 text-xs font-medium text-slate-700">{item.found}</p>
              </div>
              <Button
                icon={<ArrowRight className="h-4 w-4" />}
                aria-label={`Open ${item.title}`}
                onClick={() => navigate(item.path)}
              >
                Open
              </Button>
            </CardBody>
          </Card>
        ))}
      </div>

      <div className="mb-5">
        <StatStrip
          items={[
            { label: 'Test Cases', value: counts.testCases },
            { label: 'Bug Reports', value: counts.reports },
          ]}
        />
      </div>

      <Card>
        <CardHeader title="Project settings" description="Click Edit above to change them." />
        <CardBody>
          <dl className="grid grid-cols-1 gap-4 text-sm sm:grid-cols-2">
            <div>
              <dt className="text-xs font-medium text-slate-500">Website URL</dt>
              <dd className="mt-0.5 break-all text-slate-900">{project.base_url}</dd>
            </div>
            <div>
              <dt className="text-xs font-medium text-slate-500">Environment</dt>
              <dd className="mt-1">
                <Badge tone={project.environment_type === 'production' ? 'red' : 'blue'}>
                  {statusLabel(project.environment_type)}
                </Badge>
              </dd>
            </div>
            <div>
              <dt className="text-xs font-medium text-slate-500">API Base URL</dt>
              <dd className="mt-0.5 break-all text-slate-900">{project.api_base_url ?? '—'}</dd>
            </div>
            <div>
              <dt className="text-xs font-medium text-slate-500">Swagger / OpenAPI URL</dt>
              <dd className="mt-0.5 break-all text-slate-900">{project.swagger_url ?? '—'}</dd>
            </div>
            <div>
              <dt className="text-xs font-medium text-slate-500">Allowed Domains</dt>
              <dd className="mt-1 text-slate-900">{project.allowed_domains.join(', ')}</dd>
            </div>
            <div>
              <dt className="text-xs font-medium text-slate-500">Created / Updated</dt>
              <dd className="mt-1 text-slate-700">
                {formatDateTime(project.created_at)} · Updated{' '}
                {formatDateTime(project.updated_at)}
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
