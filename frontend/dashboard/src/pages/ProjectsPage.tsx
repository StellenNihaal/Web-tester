import { useCallback, useEffect, useMemo, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { Eye, Globe, Pencil, Plus, Search, Server, Trash2 } from 'lucide-react';
import {
  createProject,
  deleteProject,
  listProjects,
  updateProject,
  type Project,
  type ProjectCreatePayload,
} from '../api/projects';
import { formatDate } from '../components/dateTime';
import { PageHeader } from '../components/layout/PageHeader';
import { statusLabel } from '../components/testing/grouping';
import { testingPath } from '../components/testing/testingPaths';
import { ProjectFormModal } from '../components/projects/ProjectFormModal';
import {
  Badge,
  Button,
  ConfirmDialog,
  DataTable,
  Input,
  LoadingState,
  Notice,
  Select,
  useToast,
  type TableColumn,
} from '../components/ui';

export function ProjectsPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const { showToast } = useToast();

  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [search, setSearch] = useState('');
  const [envFilter, setEnvFilter] = useState('');

  // New Project on the dashboard opens the form right away.
  const [formOpen, setFormOpen] = useState(Boolean((location.state as { create?: boolean } | null)?.create));
  const [editingProject, setEditingProject] = useState<Project | null>(null);
  const [deletingProject, setDeletingProject] = useState<Project | null>(null);
  const [deleteLoading, setDeleteLoading] = useState(false);

  const loadProjects = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await listProjects();
      setProjects(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load projects.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadProjects();
  }, [loadProjects]);

  const filteredProjects = useMemo(() => {
    const q = search.trim().toLowerCase();
    return projects.filter((p) => {
      if (envFilter && p.environment_type !== envFilter) return false;
      if (!q) return true;
      return (
        p.name.toLowerCase().includes(q) ||
        p.base_url.toLowerCase().includes(q) ||
        p.allowed_domains.some((d) => d.toLowerCase().includes(q))
      );
    });
  }, [projects, search, envFilter]);

  const handleSave = async (payload: ProjectCreatePayload) => {
    if (editingProject) {
      const updated = await updateProject(editingProject.id, payload);
      showToast({
        title: 'Project updated',
        message: `${updated.name} was updated.`,
        variant: 'success',
      });
    } else {
      const created = await createProject(payload);
      showToast({
        title: 'Project created',
        message: `${created.name} was registered.`,
        variant: 'success',
      });
    }
    await loadProjects();
  };

  const handleConfirmDelete = async () => {
    if (!deletingProject) return;
    setDeleteLoading(true);
    try {
      await deleteProject(deletingProject.id);
      showToast({
        title: 'Project deleted',
        message: `${deletingProject.name} was removed.`,
        variant: 'info',
      });
      setDeletingProject(null);
      await loadProjects();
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

  const columns: TableColumn<Project>[] = [
    {
      key: 'name',
      header: 'Project',
      render: (p) => (
        <div>
          <button
            type="button"
            onClick={() => navigate(`/projects/${p.id}`)}
            className="text-left font-semibold text-slate-900 hover:text-blue-700 hover:underline"
          >
            {p.name}
          </button>
          <div className="break-all text-xs text-slate-500" title={`Allowed domains: ${p.allowed_domains.join(', ')}`}>
            {p.base_url}
          </div>
        </div>
      ),
    },
    {
      key: 'environment',
      header: 'Environment',
      render: (p) => (
        <Badge tone={p.environment_type === 'production' ? 'red' : 'blue'}>
          {statusLabel(p.environment_type)}
        </Badge>
      ),
    },
    {
      key: 'created_at',
      header: 'Created',
      render: (p) => (
        <span className="text-xs text-slate-500">
          {formatDate(p.created_at)}
        </span>
      ),
    },
    {
      key: 'actions',
      header: '',
      className: 'text-right',
      render: (p) => (
        <div className="inline-flex items-center justify-end gap-1">
          <Button
            variant="secondary"
            size="sm"
            icon={<Globe className="h-3.5 w-3.5" />}
            onClick={() => navigate(testingPath('frontend', 'setup', { projectId: p.id }))}
          >
            Test website
          </Button>
          <Button
            variant="secondary"
            size="sm"
            icon={<Server className="h-3.5 w-3.5" />}
            onClick={() => navigate(testingPath('backend', 'setup', { projectId: p.id }))}
          >
            Test API
          </Button>
          <Button
            variant="ghost"
            size="sm"
            aria-label={`View ${p.name}`}
            title="View"
            icon={<Eye className="h-4 w-4" />}
            onClick={() => navigate(`/projects/${p.id}`)}
          />
          <Button
            variant="ghost"
            size="sm"
            aria-label={`Edit ${p.name}`}
            title="Edit"
            icon={<Pencil className="h-4 w-4" />}
            onClick={() => {
              setEditingProject(p);
              setFormOpen(true);
            }}
          />
          <Button
            variant="ghost"
            size="sm"
            aria-label={`Delete ${p.name}`}
            title="Delete"
            icon={<Trash2 className="h-4 w-4 text-red-600" />}
            onClick={() => setDeletingProject(p)}
          />
        </div>
      ),
    },
  ];

  return (
    <>
      <PageHeader
        title="Projects"
        description="The websites and APIs you test."
        actions={
          <Button
            variant="primary"
            size="md"
            icon={<Plus className="h-4 w-4" />}
            onClick={() => {
              setEditingProject(null);
              setFormOpen(true);
            }}
          >
            New Project
          </Button>
        }
      />

      {error && (
        <Notice tone="error" className="mb-5">
          {error}
        </Notice>
      )}

      <div className="mb-4 grid grid-cols-1 gap-3 sm:grid-cols-[minmax(0,1fr)_12rem]">
          <div className="relative">
            <Input
              aria-label="Search projects"
              placeholder="Search by name, URL, or domain..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="pl-9"
            />
            <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
          </div>

          <Select
            aria-label="Filter by environment"
            value={envFilter}
            onChange={(e) => setEnvFilter(e.target.value)}
            options={[
              { value: '', label: 'All Environments' },
              { value: 'staging', label: 'Staging' },
              { value: 'qa', label: 'QA' },
              { value: 'sandbox', label: 'Sandbox' },
              { value: 'production', label: 'Production' },
            ]}
          />

      </div>

      {loading ? (
        <LoadingState title="Loading projects" description="Fetching registered target projects..." />
      ) : (
        <DataTable
          columns={columns}
          data={filteredProjects}
          rowKey={(p) => p.id}
          emptyTitle={projects.length === 0 ? 'No projects yet' : 'No matching projects'}
          emptyDescription={
            projects.length === 0
              ? 'Create your first project to begin website and API discovery.'
              : 'Try adjusting your search query or filters.'
          }
        />
      )}

      <ProjectFormModal
        open={formOpen}
        onClose={() => {
          setFormOpen(false);
          setEditingProject(null);
          if (location.state) navigate('/projects', { replace: true }); // not again on reload
        }}
        onSubmit={handleSave}
        initialProject={editingProject}
      />

      <ConfirmDialog
        open={Boolean(deletingProject)}
        onClose={() => setDeletingProject(null)}
        onConfirm={() => void handleConfirmDelete()}
        title="Delete Project"
        message={`Are you sure you want to delete "${deletingProject?.name}"? This will remove all associated discovered pages, endpoints, test cases, runs, and bug reports.`}
        confirmLabel="Delete Project"
        danger
        loading={deleteLoading}
      />
    </>
  );
}
