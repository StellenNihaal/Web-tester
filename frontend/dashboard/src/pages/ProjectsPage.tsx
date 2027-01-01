import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  AppWindow, ArrowDown, ArrowUp, ArrowUpDown, ChevronLeft, ChevronRight, Ellipsis, Eye, Globe, Layers, LayoutGrid, Pencil, Plus, Server, Settings, Trash2, Workflow,
  type LucideIcon,
} from 'lucide-react';
import {
  createProject,
  deleteProject,
  listProjectFacts,
  listProjects,
  updateProject,
  type Project,
  type ProjectCreatePayload,
  type ProjectListFacts,
} from '../api/projects';
import { FilterButton, SearchField, Separator, SortHeader } from '../components/chat/ListTools';
import { Popover } from '../components/chat/Popover';
import { StateBadge } from '../components/chat/ResultParts';
import { longDateTime, shortAgo } from '../components/dateTime';
import { initialsOf } from '../components/initials';
import { PageHeader } from '../components/layout/PageHeader';
import { placeAddress } from '../components/chat/places';
import { ProjectFormModal } from '../components/projects/ProjectFormModal';
import { Badge, Button, ConfirmDialog, LoadingState, Notice, Select, useToast } from '../components/ui';

type Source = 'all' | 'web' | 'github';
const SOURCES: { key: Source; label: string; icon: LucideIcon }[] = [
  { key: 'all', label: 'All', icon: LayoutGrid },
  { key: 'web', label: 'Web Portal', icon: AppWindow },
  { key: 'github', label: 'GitHub Action', icon: Workflow },
];
const SORTS = { name: 'Project Name', activity: 'Last Activity', created: 'Created At' };
type SortKey = keyof typeof SORTS;

const MENU_ROW = 'flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-sm hover:bg-slate-100';
const PAGE_BUTTON = 'flex items-center gap-1 rounded-lg px-1.5 py-1 enabled:hover:text-slate-900 disabled:opacity-50';

function outcome(latest: ProjectListFacts['latest'] | undefined): string {
  if (!latest) return '';
  if (latest.failed + latest.blocked > 0) return 'problems';
  return latest.passed > 0 ? 'passed' : 'none';
}

function Results({ latest }: { latest: ProjectListFacts['latest'] }) {
  const states = (['failed', 'blocked', 'passed'] as const).filter((s) => latest[s] > 0);
  if (states.length === 0) return <span className="text-slate-400">Not run yet</span>;
  return (
    <span className="flex gap-1">
      {states.map((s) => (
        <span key={s} role="img" aria-label={`${latest[s]} ${s}`}>
          <StateBadge state={s} text={String(latest[s])} />
        </span>
      ))}
    </span>
  );
}

function Tag({ children, dot = false }: { children: ReactNode; dot?: boolean }) {
  return (
    <span className="inline-flex items-center gap-1.5 rounded-md border border-slate-200 bg-white px-2 py-0.5 text-xs font-medium text-slate-800">
      {dot && <span className="h-1.5 w-1.5 rounded-full border border-slate-500" aria-hidden="true" />}
      {children}
    </span>
  );
}

interface RowMenuProps {
  name: string;
  mayDelete: boolean;
  /** Opens a testing module, or the settings of the project. */
  onGo: (module?: 'frontend' | 'backend') => void;
  onEdit: () => void;
  onDelete: () => void;
}

function RowMenu({ name, mayDelete, onGo, onEdit, onDelete }: RowMenuProps) {
  const entries: [string, LucideIcon, () => void][] = [
    ['Test website', Globe, () => onGo('frontend')],
    ['Test API', Server, () => onGo('backend')],
    ['Settings', Settings, () => onGo()],
    ['Edit', Pencil, onEdit],
  ];
  return (
    <Popover
      width={180}
      trigger={(props) => (
        <button type="button" aria-label={`Actions for ${name}`} title="Actions" className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-200/60 hover:text-slate-900" {...props}>
          <Ellipsis className="h-4 w-4" />
        </button>
      )}
    >
      {(close) => (
        // Drawn elsewhere on the page, but for React still inside the row, which opens the project.
        <div onClick={(e) => e.stopPropagation()}>
          {entries.map(([label, Icon, go]) => (
            <button key={label} type="button" className={MENU_ROW} onClick={() => { close(); go(); }}>
              <Icon className="h-4 w-4 text-slate-500" aria-hidden="true" />
              {label}
            </button>
          ))}
          {mayDelete && (
            <button type="button" className={`${MENU_ROW} text-red-700`} onClick={() => { close(); onDelete(); }}>
              <Trash2 className="h-4 w-4" aria-hidden="true" />
              Delete
            </button>
          )}
        </div>
      )}
    </Popover>
  );
}

/** Every project with its latest results. A click on a row opens the project. */
export function ProjectsPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const { showToast } = useToast();

  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [search, setSearch] = useState('');
  const [envFilter, setEnvFilter] = useState('');
  const [result, setResult] = useState('');
  const [source, setSource] = useState<Source>('all');
  const [sort, setSort] = useState<{ key: SortKey; up: boolean }>({ key: 'created', up: false });
  const [rows, setRows] = useState(25);
  const [page, setPage] = useState(0);
  const [facts, setFacts] = useState<Record<number, ProjectListFacts>>({});

  // New Project on the dashboard opens the form right away.
  const [formOpen, setFormOpen] = useState(Boolean((location.state as { create?: boolean } | null)?.create));
  const [editingProject, setEditingProject] = useState<Project | null>(null);
  const [deletingProject, setDeletingProject] = useState<Project | null>(null);
  const [deleteLoading, setDeleteLoading] = useState(false);

  const loadProjects = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      // Without the facts the list is still of use.
      const [data, more] = await Promise.all([listProjects(), listProjectFacts().catch(() => [])]);
      setProjects(data);
      setFacts(Object.fromEntries(more.map((f) => [f.project_id, f])));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load projects.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadProjects();
  }, [loadProjects]);

  const matching = useMemo(() => {
    const q = search.trim().toLowerCase();
    const moment = (p: Project) => (sort.key === 'activity' ? (facts[p.id]?.last_activity ?? '') : p.created_at);
    return projects
      .filter((p) => {
        if (envFilter && p.environment_type !== envFilter) return false;
        if (result && outcome(facts[p.id]?.latest) !== result) return false;
        if (source !== 'all' && (source === 'github') !== Boolean(facts[p.id]?.github_action)) return false;
        return [p.name, p.base_url, ...p.allowed_domains].some((text) => text.toLowerCase().includes(q));
      })
      .sort((a, b) => {
        const order = sort.key === 'name' ? a.name.localeCompare(b.name) : moment(a).localeCompare(moment(b));
        return (order || a.id - b.id) * (sort.up ? 1 : -1);
      });
  }, [projects, facts, search, envFilter, result, source, sort]);
  const pages = Math.max(1, Math.ceil(matching.length / rows));
  const current = Math.min(page, pages - 1);
  const shown = matching.slice(current * rows, (current + 1) * rows);
  /** Fewer projects to show: from the first page on. */
  const narrow = <T,>(set: (value: T) => void) => (value: T) => {
    set(value);
    setPage(0);
  };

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

  const openForm = (project: Project | null) => {
    setEditingProject(project);
    setFormOpen(true);
  };
  const sortBy = (key: SortKey) => setSort((now) => ({ key, up: now.key === key ? !now.up : key === 'name' }));
  const sortHead = (key: SortKey, label: string, className = '') => (
    <th scope="col" className={`px-3 py-2.5 font-normal ${className}`} aria-sort={sort.key === key ? (sort.up ? 'ascending' : 'descending') : undefined}>
      {sort.key === key ? (
        <SortHeader up={sort.up} onToggle={() => sortBy(key)}>
          {label}
        </SortHeader>
      ) : (
        <button type="button" onClick={() => sortBy(key)} className="hover:text-slate-900">
          {label}
        </button>
      )}
    </th>
  );

  return (
    <div className="flex min-h-[calc(100vh-6.5rem)] flex-col">
      <PageHeader title="All Projects" description="Every project in this workspace, with its latest results." />

      {error && (
        <Notice tone="error" className="mb-5">
          {error}
        </Notice>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <SearchField label="Search projects" value={search} onChange={narrow(setSearch)} />
        <Separator />
        <FilterButton
          filters={[
            {
              label: 'Environment', value: envFilter, onChange: narrow(setEnvFilter),
              options: [
                { value: '', label: 'All' },
                { value: 'staging', label: 'Staging' },
                { value: 'qa', label: 'QA' },
                { value: 'sandbox', label: 'Sandbox' },
                { value: 'production', label: 'Production' },
              ],
            },
            {
              label: 'Latest results', value: result, onChange: narrow(setResult),
              options: [
                { value: '', label: 'All' },
                { value: 'problems', label: 'Something failed or was blocked' },
                { value: 'passed', label: 'Everything passed' },
                { value: 'none', label: 'Not run yet' },
              ],
            },
          ]}
        />
        <Popover
          width={200}
          trigger={(props) => (
            <button type="button" aria-label="Sort" title="Sort" className="flex h-9 w-9 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-600 hover:bg-slate-50" {...props}>
              <ArrowUpDown className="h-4 w-4" />
            </button>
          )}
        >
          {(close) =>
            (Object.keys(SORTS) as SortKey[]).map((key) => (
              <button key={key} type="button" aria-pressed={sort.key === key} className={MENU_ROW} onClick={() => { sortBy(key); close(); }}>
                <span className="flex-1">{SORTS[key]}</span>
                {sort.key === key && (sort.up ? <ArrowUp className="h-3.5 w-3.5" aria-label="ascending" /> : <ArrowDown className="h-3.5 w-3.5" aria-label="descending" />)}
              </button>
            ))
          }
        </Popover>
        <Button variant="primary" size="md" className="ml-auto" icon={<Plus className="h-4 w-4" />} onClick={() => openForm(null)}>
          New Project
        </Button>
      </div>

      <div role="group" aria-label="Source" className="mt-3 flex flex-wrap gap-1">
        {SOURCES.map(({ key, label, icon: Icon }) => (
          <button
            key={key}
            type="button"
            aria-pressed={source === key}
            onClick={() => narrow(setSource)(key)}
            className={`flex h-8 items-center gap-2 rounded-lg px-2.5 text-sm font-medium ${source === key ? 'bg-slate-200/70 text-slate-900' : 'text-slate-500 hover:bg-slate-100 hover:text-slate-900'}`}
          >
            <Icon className="h-4 w-4" aria-hidden="true" />
            {label}
          </button>
        ))}
      </div>

      {loading ? (
        <LoadingState title="Loading projects" />
      ) : shown.length === 0 ? (
        <div className="flex-1 py-20 text-center">
          <h2 className="text-sm font-medium text-slate-900">{projects.length === 0 ? 'No projects yet' : 'No matching projects'}</h2>
          <p className="mt-1.5 text-sm text-slate-500">
            {projects.length === 0 ? 'Create your first project to start testing a website or an API.' : 'Try another search or other filters.'}
          </p>
        </div>
      ) : (
        <div className="relative mt-2 flex-1 overflow-x-auto">
          <table className="w-full min-w-[56rem] text-left text-sm">
            <thead className="border-b border-slate-200 text-xs text-slate-500">
              <tr className="whitespace-nowrap">
                {sortHead('name', 'Project Name', 'w-[30%]')}
                <th scope="col" className="px-3 font-normal">Latest Results</th>
                {sortHead('activity', 'Last Activity')}
                {sortHead('created', 'Created At')}
                <th scope="col" className="px-3 font-normal">Source</th>
                <th scope="col" className="px-3 font-normal">Type</th>
                <th scope="col" className="px-3 font-normal">Creator</th>
                <th scope="col"><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {shown.map((p) => {
                const more = facts[p.id];
                return (
                  // The whole row opens the project; the button in it is for the keyboard.
                  <tr key={p.id} className="cursor-pointer hover:bg-slate-50" onClick={() => navigate(`/?project=${p.id}`)}>
                    <td className="px-3 py-3.5">
                      <span className="flex items-center gap-2">
                        <Layers className="h-4 w-4 shrink-0 text-slate-500" aria-hidden="true" />
                        <button type="button" title={p.base_url} className="break-words text-left font-medium text-slate-900">
                          {p.name}
                        </button>
                        {p.environment_type === 'production' && <Badge tone="red">Production</Badge>}
                        {more?.is_shared && (
                          <span role="img" aria-label="Shared with you" title="Shared with you" className="rounded-md bg-amber-100 px-1.5 py-0.5 text-amber-800">
                            <Eye className="h-3.5 w-3.5" aria-hidden="true" />
                          </span>
                        )}
                      </span>
                    </td>
                    <td className="whitespace-nowrap px-3">{more ? <Results latest={more.latest} /> : <span className="text-slate-400">—</span>}</td>
                    <td className="whitespace-nowrap px-3 text-slate-500" title={more && longDateTime(more.last_activity)}>
                      {more ? shortAgo(more.last_activity) : '—'}
                    </td>
                    <td className="whitespace-nowrap px-3 text-slate-500">{longDateTime(p.created_at)}</td>
                    <td className="whitespace-nowrap px-3">
                      <Tag>{more?.github_action ? 'GitHub Action' : 'Web Portal'}</Tag>
                    </td>
                    <td className="whitespace-nowrap px-3">
                      <span className="flex gap-1">
                        <Tag dot>Frontend</Tag>
                        {more?.has_api && <Tag dot>Backend</Tag>}
                      </span>
                    </td>
                    <td className="px-3">
                      {more && (
                        <span role="img" aria-label={more.creator} title={more.creator} className="flex h-6 w-6 items-center justify-center rounded-full bg-teal-600 text-[10px] font-semibold text-white">
                          {initialsOf(more.creator)}
                        </span>
                      )}
                    </td>
                    <td className="px-2" onClick={(e) => e.stopPropagation()}>
                      <RowMenu
                        name={p.name}
                        mayDelete={more?.may_delete ?? true}
                        onGo={(module) => navigate(placeAddress(p.id, module === 'frontend' ? 'website' : module === 'backend' ? 'api' : 'general'))}
                        onEdit={() => openForm(p)}
                        onDelete={() => setDeletingProject(p)}
                      />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 pt-3 text-sm">
        <Select
          aria-label="Rows per page"
          value={String(rows)}
          onChange={(e) => { setRows(Number(e.target.value)); setPage(0); }}
          options={[10, 25, 50, 100].map((n) => ({ value: String(n), label: `${n} Rows` }))}
        />
        <nav aria-label="Pages" className="flex items-center gap-3 text-slate-500">
          <button type="button" disabled={current === 0} onClick={() => setPage(current - 1)} className={PAGE_BUTTON}>
            <ChevronLeft className="h-4 w-4" aria-hidden="true" />
            Previous
          </button>
          <span aria-current="page" title={`Page ${current + 1} of ${pages}`} className="flex h-8 min-w-8 items-center justify-center rounded-lg border border-slate-200 bg-white px-2 font-medium text-slate-900">
            {current + 1}
          </span>
          <button type="button" disabled={current >= pages - 1} onClick={() => setPage(current + 1)} className={PAGE_BUTTON}>
            Next
            <ChevronRight className="h-4 w-4" aria-hidden="true" />
          </button>
        </nav>
      </div>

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
    </div>
  );
}
