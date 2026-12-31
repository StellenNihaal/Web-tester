import { useCallback, useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { FileCode2, Play, Trash2 } from 'lucide-react';
import {
  deleteCodeAnalysis,
  enqueueCodeAnalysisJob,
  getCodeAnalysis,
  getCodeOptions,
  listCodeAnalyses,
  uploadCode,
  type CodeAnalysis,
  type CodeAnalysisSummary,
  type CodeFinding,
  type CodeOptions,
  type CodeSeverity,
} from '../api/codeApi';
import type { Project } from '../api/projects';
import { formatDateTime } from '../components/dateTime';
import { PageHeader } from '../components/layout/PageHeader';
import { ProjectPicker } from '../components/testing/ProjectPicker';
import { testingPath } from '../components/testing/testingPaths';
import { useSelectedProject } from '../components/testing/useSelectedProject';
import {
  Badge,
  Button,
  Card,
  CardBody,
  CardHeader,
  Checkbox,
  ChoiceTabs,
  DataTable,
  EmptyState,
  GroupSection,
  Input,
  JobProgress,
  LoadingState,
  Notice,
  Select,
  StatStrip,
  type BadgeTone,
} from '../components/ui';
import { useBackgroundJobs } from '../context/BackgroundJobsContext';

const SEVERITY: Record<CodeSeverity, { label: string; tone: BadgeTone }> = {
  critical: { label: 'Critical', tone: 'red' },
  high: { label: 'High', tone: 'red' },
  medium: { label: 'Medium', tone: 'amber' },
  low: { label: 'Low', tone: 'neutral' },
};
const SEVERITIES = Object.keys(SEVERITY) as CodeSeverity[];

function CodeBlock({ children }: { children: string }) {
  return (
    <pre className="mt-1 overflow-x-auto rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 font-mono text-xs text-slate-800">
      {children}
    </pre>
  );
}

function FindingItem({ finding }: { finding: CodeFinding }) {
  return (
    <li className="px-4 py-3.5 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={SEVERITY[finding.severity].tone}>{SEVERITY[finding.severity].label}</Badge>
        <h3 className="font-semibold text-slate-900">{finding.title}</h3>
      </div>
      <p className="mt-1 break-all font-mono text-xs text-slate-500">
        {finding.file}:{finding.line}
        {finding.note && ` · ${finding.note}`}
      </p>
      {finding.code && <CodeBlock>{finding.code}</CodeBlock>}
      <p className="mt-2 text-slate-600">{finding.why}</p>
      <p className="mt-1 text-slate-800">
        <span className="font-semibold">How to fix: </span>
        {finding.fix}
      </p>
      {finding.fixed_code && <CodeBlock>{finding.fixed_code}</CodeBlock>}
    </li>
  );
}

function FindingsView({ findings }: { findings: CodeFinding[] }) {
  const [severity, setSeverity] = useState('');
  const shown = findings.filter((f) => !severity || f.severity === severity);
  // Sorted by seriousness, so the area with the worst problem comes first.
  const areas = [...new Set(shown.map((f) => f.area))];
  if (findings.length === 0) {
    return (
      <EmptyState
        title="No likely bugs found"
        description="The rules found nothing suspicious. That does not prove that the code has no bugs, so run the tests as well."
      />
    );
  }
  return (
    <div className="space-y-3">
      <div className="w-48">
        <Select
          aria-label="How serious"
          value={severity}
          onChange={(e) => setSeverity(e.target.value)}
          options={[
            { value: '', label: 'All problems' },
            ...SEVERITIES.map((s) => ({ value: s, label: `${SEVERITY[s].label} only` })),
          ]}
        />
      </div>
      {shown.length === 0 && (
        <EmptyState title="No problems of this kind" description={'Choose "All problems" to see the others.'} />
      )}
      {areas.map((area) => {
        const items = shown.filter((f) => f.area === area);
        return (
          <GroupSection key={area} label={area} count={items.length}>
            <ul className="divide-y divide-slate-100">
              {items.map((f) => (
                <FindingItem key={`${f.rule}:${f.file}:${f.line}`} finding={f} />
              ))}
            </ul>
          </GroupSection>
        );
      })}
    </div>
  );
}

function ResultView({ analysis, onDelete }: { analysis: CodeAnalysis; onDelete: () => void }) {
  const navigate = useNavigate();
  const [view, setView] = useState<'findings' | 'routes'>('findings');
  const { findings, routes, notes, frameworks, languages } = analysis.results;
  return (
    <div className="space-y-4">
      <StatStrip
        items={[
          { label: 'Files checked', value: analysis.files_checked },
          { label: 'API endpoints', value: analysis.endpoint_count },
          {
            label: 'Critical and high',
            value: analysis.critical_count + analysis.high_count,
            tone: analysis.critical_count + analysis.high_count ? 'red' : 'neutral',
          },
          { label: 'Medium', value: analysis.medium_count, tone: analysis.medium_count ? 'amber' : 'neutral' },
          { label: 'Low', value: analysis.low_count },
        ]}
      />
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-xs text-slate-500">
          {[...frameworks, ...languages.map((l) => `${l.name} (${l.files})`)].join(' · ')}
          {analysis.ai_used ? ' · The AI may read this code' : ' · This code is not sent to the AI'}
        </p>
        <div className="flex flex-wrap gap-2">
          <Button
            variant="secondary"
            size="sm"
            onClick={() => navigate(testingPath('backend', 'test-cases', { projectId: analysis.project_id }))}
          >
            Open API tests
          </Button>
          <Button variant="secondary" size="sm" icon={<Trash2 className="h-3.5 w-3.5" />} onClick={onDelete}>
            Delete result and code
          </Button>
        </div>
      </div>
      {notes.length > 0 && (
        <Notice>
          <ul className="space-y-0.5 text-xs">
            {notes.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        </Notice>
      )}
      <ChoiceTabs<'findings' | 'routes'>
        label="Result view"
        value={view}
        onChange={setView}
        options={[
          { value: 'findings', label: `Likely bugs (${findings.length})` },
          { value: 'routes', label: `Addresses (${routes.length})` },
        ]}
      />
      {view === 'findings' ? (
        <FindingsView findings={findings} />
      ) : (
        <DataTable
          data={routes}
          rowKey={(r) => `${r.method} ${r.path} ${r.file}:${r.line}`}
          columns={[
            {
              key: 'address',
              header: 'Address',
              render: (r) => (
                <span className="break-all font-mono text-xs">
                  <span className="font-semibold">{r.method}</span> {r.path}
                </span>
              ),
            },
            { key: 'kind', header: 'Kind', render: (r) => (r.kind === 'api' ? 'API' : 'Page') },
            { key: 'login', header: 'Login check', render: (r) => (r.auth_required ? 'Yes' : 'Not seen') },
            {
              key: 'file',
              header: 'In the code',
              render: (r) => (
                <span className="break-all font-mono text-xs text-slate-600">
                  {r.file}:{r.line}
                </span>
              ),
            },
          ]}
        />
      )}
    </div>
  );
}

function ProjectCode({ project }: { project: Project }) {
  const [searchParams, setSearchParams] = useSearchParams();
  const { activeJobs, lastFinishedJob, trackJob, cancelJob } = useBackgroundJobs();
  const [options, setOptions] = useState<CodeOptions | null>(null);
  const [source, setSource] = useState<'zip' | 'folder'>('zip');
  const [file, setFile] = useState<File | null>(null);
  const [folder, setFolder] = useState('');
  // null: the user has not chosen yet
  const [aiChoice, setAiChoice] = useState<boolean | null>(null);
  const [writeTests, setWriteTests] = useState(true);
  const [analyses, setAnalyses] = useState<CodeAnalysisSummary[]>([]);
  const [analysis, setAnalysis] = useState<CodeAnalysis | null>(null);
  const [loading, setLoading] = useState(true);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const projectId = project.id;
  const activeJob = activeJobs.find((j) => j.project_id === projectId && j.job_type === 'code_analysis');
  const wantedId = Number(searchParams.get('analysis'));
  const analysisId = (analyses.find((a) => a.id === wantedId) ?? analyses[0])?.id ?? null;
  const aiAvailable = options?.ai_available ?? false;
  const useAi = aiAvailable && (aiChoice ?? !options?.ai_may_keep_code);

  const show = useCallback(
    (id: number) => setSearchParams({ project: String(projectId), analysis: String(id) }, { replace: true }),
    [projectId, setSearchParams],
  );

  const load = useCallback(async () => {
    try {
      const [found, allowed] = await Promise.all([listCodeAnalyses(projectId), getCodeOptions(projectId)]);
      setAnalyses(found);
      setOptions(allowed);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The code analyses could not be loaded.');
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (lastFinishedJob?.project_id !== projectId || lastFinishedJob.job_type !== 'code_analysis') return;
    if (lastFinishedJob.status === 'failed') {
      setError(lastFinishedJob.error_details || 'The code analysis failed.');
      return;
    }
    const newId = lastFinishedJob.result_reference?.code_analysis_id;
    if (typeof newId === 'number') void load().then(() => show(newId));
  }, [lastFinishedJob, projectId, load, show]);

  useEffect(() => {
    if (analysisId === null) return;
    let stale = false;
    getCodeAnalysis(analysisId)
      .then((found) => {
        if (!stale) setAnalysis(found);
      })
      .catch((err: unknown) => {
        if (!stale) setError(err instanceof Error ? err.message : 'The result could not be loaded.');
      });
    return () => {
      stale = true;
    };
  }, [analysisId]);

  const start = async () => {
    setError(null);
    if (source === 'zip' && file && options && file.size > options.max_upload_bytes) {
      setError(
        `The ZIP file is larger than ${Math.round(options.max_upload_bytes / 1048576)} MB. Leave out node_modules, vendor and media.`,
      );
      return;
    }
    setStarting(true);
    try {
      const from =
        source === 'zip' && file
          ? { upload_id: (await uploadCode(projectId, file)).upload_id, source_name: file.name.slice(0, 200) }
          : { folder: folder.trim() };
      trackJob(
        await enqueueCodeAnalysisJob(projectId, { ...from, use_ai: useAi, generate_tests: writeTests && aiAvailable }),
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The code analysis could not be started.');
    } finally {
      setStarting(false);
    }
  };

  const remove = async (id: number) => {
    if (!window.confirm('Delete this result and the stored code? Tests and bug reports stay.')) return;
    try {
      await deleteCodeAnalysis(id);
      setAnalysis(null);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The result could not be deleted.');
    }
  };

  if (loading) return <LoadingState title="Loading Code Analysis" />;

  return (
    <div className="space-y-5">
      {error && <Notice tone="error">{error}</Notice>}
      <Card>
        <CardHeader
          title="Analyse the source code"
          description="Finds the addresses and likely bugs, and shows later where in the code a failed test belongs. The code is only read: it is never run or changed."
        />
        <CardBody className="space-y-4">
          {options?.folders_allowed && (
            <ChoiceTabs<'zip' | 'folder'>
              label="Where the code is"
              value={source}
              onChange={setSource}
              options={[
                { value: 'zip', label: 'ZIP file' },
                { value: 'folder', label: 'Folder on the server' },
              ]}
            />
          )}
          {source === 'zip' ? (
            <Input
              label="Code as a ZIP file"
              type="file"
              accept=".zip"
              hint="Python, JavaScript, TypeScript, Vue, Svelte and PHP. Leave out node_modules and vendor. Files such as .env are ignored."
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            />
          ) : (
            <Input
              label="Folder"
              value={folder}
              placeholder="C:\xampp\htdocs\my-shop"
              hint="Must be inside one of the folders allowed in CODE_FOLDERS."
              onChange={(e) => setFolder(e.target.value)}
            />
          )}
          <Checkbox
            label="Let the AI read the code"
            description={
              aiAvailable
                ? 'Sends parts of the code to the AI service, with passwords and keys masked. Finds more bugs, and gives better tests and fixes.' +
                  (options?.ai_may_keep_code
                    ? ' Warning: the backup AI uses free models, whose providers may keep the code and train on it.'
                    : '')
                : 'No AI key is set, so only the fixed rules check the code.'
            }
            checked={useAi}
            disabled={!aiAvailable}
            onChange={(e) => setAiChoice(e.target.checked)}
          />
          <Checkbox
            label="Then write API tests for the endpoints found"
            description={
              project.auto_run_new_tests
                ? 'Needs the AI. The most critical ones start by themselves, because that is switched on for this project.'
                : 'Needs the AI. They run when you click Execute.'
            }
            checked={writeTests && aiAvailable}
            disabled={!aiAvailable}
            onChange={(e) => setWriteTests(e.target.checked)}
          />
          <Button
            icon={<Play className="h-4 w-4" />}
            loading={starting}
            disabled={!!activeJob || (source === 'zip' ? !file : !folder.trim())}
            onClick={() => void start()}
          >
            Analyse Code
          </Button>
          {activeJob && (
            <JobProgress
              label="Code analysis is running"
              percent={activeJob.progress_percent}
              step={activeJob.current_step}
              onCancel={() => void cancelJob(activeJob.id)}
            />
          )}
        </CardBody>
      </Card>

      {analyses.length > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-base font-semibold text-slate-900">Result</h2>
          <div className="w-full sm:w-96">
            <Select
              aria-label="Code analysis"
              value={String(analysisId)}
              onChange={(e) => show(Number(e.target.value))}
              options={analyses.map((a) => ({
                value: String(a.id),
                label: `${formatDateTime(a.created_at)} · ${a.source_name}`,
              }))}
            />
          </div>
        </div>
      )}
      {analysis && analysis.id === analysisId && (
        <ResultView key={analysis.id} analysis={analysis} onDelete={() => void remove(analysis.id)} />
      )}
    </div>
  );
}

/** Reads the project's source code: addresses, likely bugs, and API tests written from it. */
export function CodeAnalysisPage() {
  const { projects, project, loading, error, selectProject } = useSelectedProject();
  if (loading) return <LoadingState title="Loading Code Analysis" />;
  return (
    <>
      <PageHeader
        title="Code Analysis"
        actions={project && <ProjectPicker projects={projects} project={project} onSelect={selectProject} />}
      />
      {error && (
        <Notice tone="error" className="mb-5">
          {error}
        </Notice>
      )}
      {project ? (
        <ProjectCode key={project.id} project={project} />
      ) : (
        !error && (
          <EmptyState
            title="No projects available"
            description="Create a project in the Projects module first."
            icon={<FileCode2 className="h-5 w-5" />}
          />
        )
      )}
    </>
  );
}
