import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Eye, Pencil, Plus, Search, Trash2 } from 'lucide-react';
import {
  createProject,
  deleteProject,
  listProjects,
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
  ConfirmDialog,
  DataTable,
  Input,
  LoadingState,
  Select,
  useToast,
  type TableColumn,
} from '../components/ui';

export function ProjectsPage() {
  const navigate = useNavigate();
  const { showToast } = useToast();

  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [search, setSearch] = useState('');
  const [envFilter, setEnvFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');

  const [formOpen, setFormOpen] = useState(false);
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
      if (statusFilter === 'verified' && !p.target_verified) return false;
      if (statusFilter === 'pending' && p.target_verified) return false;
      if (!q) return true;
      return (
        p.name.toLowerCase().includes(q) ||
        p.base_url.toLowerCase().includes(q) ||
        p.allowed_domains.some((d) => d.toLowerCase().includes(q))
      );
    });
  }, [projects, search, envFilter, statusFilter]);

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
      header: 'Project Name',
      render: (p) => (
        <div>
          <button
            type="button"
            onClick={() => navigate(`/projects/${p.id}`)}
            className="font-semibold text-blue-600 hover:text-blue-700 hover:underline text-left"
          >
            {p.name}
          </button>
          <div className="text-xs text-slate-500">
            Domains: {p.allowed_domains.join(', ')}
          </div>
        </div>
      ),
    },
    {
      key: 'base_url',
      header: 'Website URL',
      render: (p) => (
        <span className="font-mono text-xs text-slate-700">{p.base_url}</span>
      ),
    },
    {
      key: 'environment',
      header: 'Environment',
      render: (p) => (
        <Badge tone={p.environment_type === 'production' ? 'red' : 'blue'}>
          {p.environment_type}
        </Badge>
      ),
    },
    {
      key: 'status',
      header: 'Status',
      render: (p) => (
        <Badge tone={p.target_verified ? 'green' : 'amber'}>
          {p.target_verified ? 'Verified' : 'Pending Verification'}
        </Badge>
      ),
    },
    {
      key: 'created_at',
      header: 'Created',
      render: (p) => (
        <span className="text-xs text-slate-500">
          {new Date(p.created_at).toLocaleDateString()}
        </span>
      ),
    },
    {
      key: 'actions',
      header: 'Actions',
      className: 'text-right',
      render: (p) => (
        <div className="inline-flex items-center justify-end gap-1">
          <Button
            variant="ghost"
            size="sm"
            aria-label={`View ${p.name}`}
            icon={<Eye className="h-3.5 w-3.5" />}
            onClick={() => navigate(`/projects/${p.id}`)}
          >
            View
          </Button>
          <Button
            variant="ghost"
            size="sm"
            aria-label={`Edit ${p.name}`}
            icon={<Pencil className="h-3.5 w-3.5" />}
            onClick={() => {
              setEditingProject(p);
              setFormOpen(true);
            }}
          >
            Edit
          </Button>
          <Button
            variant="ghost"
            size="sm"
            aria-label={`Delete ${p.name}`}
            icon={<Trash2 className="h-3.5 w-3.5 text-red-600" />}
            onClick={() => setDeletingProject(p)}
          >
            <span className="text-red-600">Delete</span>
          </Button>
        </div>
      ),
    },
  ];

  return (
    <>
      <PageHeader
        title="Projects"
        description="Manage target websites, API base URLs, allowed domains, and testing environments."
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
        <div
          role="alert"
          className="mb-6 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700"
        >
          {error}
        </div>
      )}

      <Card className="mb-6">
        <CardBody className="grid grid-cols-1 gap-3 sm:grid-cols-3">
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

          <Select
            aria-label="Filter by status"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            options={[
              { value: '', label: 'All Statuses' },
              { value: 'verified', label: 'Verified' },
              { value: 'pending', label: 'Pending Verification' },
            ]}
          />
        </CardBody>
      </Card>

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
