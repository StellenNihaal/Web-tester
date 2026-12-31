import { Fragment } from 'react';
import { Link, Navigate, Route, Routes, useLocation } from 'react-router-dom';
import { ChevronRight, Globe, Server } from 'lucide-react';
import { PageHeader } from '../components/layout/PageHeader';
import { ProjectPicker } from '../components/testing/ProjectPicker';
import {
  testingPath,
  type TestingModule,
  type TestingStep,
} from '../components/testing/testingPaths';
import { useSelectedProject } from '../components/testing/useSelectedProject';
import { EmptyState, LoadingState, Notice } from '../components/ui';
import { BackendTestingPage } from './BackendTestingPage';
import { BugDetailPage } from './BugDetailPage';
import { ExecutionDetailPage } from './ExecutionDetailPage';
import { ExecutionReportDetailPage } from './ExecutionReportDetailPage';
import { ExecutionReportsPage } from './ExecutionReportsPage';
import { ExecutionsPage } from './ExecutionsPage';
import { FrontendTestingPage } from './FrontendTestingPage';
import { ReportsPage } from './ReportsPage';
import { TestCaseDetailPage } from './TestCaseDetailPage';
import { TestCasesPage } from './TestCasesPage';

const MODULE_TEXT: Record<TestingModule, { title: string; setup: string; setupHint: string }> = {
  frontend: {
    title: 'Frontend Testing',
    setup: 'Login & Crawl',
    setupHint: 'Find the pages',
  },
  backend: {
    title: 'Backend Testing',
    setup: 'Login & APIs',
    setupHint: 'Find the endpoints',
  },
};

function TabLink({ to, active, children }: { to: string; active: boolean; children: string }) {
  return (
    <Link
      to={to}
      aria-current={active ? 'page' : undefined}
      className={`wt-segment whitespace-nowrap rounded-md px-3 py-1.5 text-sm font-medium transition-colors ${
        active ? 'wt-segment-active bg-white text-blue-700 shadow-sm' : 'text-slate-600 hover:text-slate-900'
      }`}
    >
      {children}
    </Link>
  );
}

function StepLink({
  to,
  active,
  number,
  label,
  hint,
}: {
  to: string;
  active: boolean;
  number: number;
  label: string;
  hint: string;
}) {
  return (
    <Link
      to={to}
      aria-label={`${number}. ${label}`}
      aria-current={active ? 'step' : undefined}
      className={`wt-segment wt-step flex min-w-max flex-1 items-center gap-3 rounded-lg px-3 py-2 transition-colors ${
        active ? 'wt-segment-active bg-blue-50' : 'hover:bg-slate-50'
      }`}
    >
      <span
        className={`wt-step-number flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-xs font-semibold ${
          active ? 'bg-blue-600 text-white' : 'bg-slate-100 text-slate-600'
        }`}
      >
        {number}
      </span>
      <span className={active ? '' : 'hidden sm:block'}>
        <span className={`block text-sm font-semibold ${active ? 'text-blue-800' : 'text-slate-700'}`}>
          {label}
        </span>
        <span className="hidden text-xs text-slate-500 sm:block">{hint}</span>
      </span>
    </Link>
  );
}

/** One testing module: every step from login to reports, for the project chosen at the top. */
export function TestingModulePage({ module }: { module: TestingModule }) {
  const { pathname } = useLocation();
  const { projects, project, loading, error, selectProject, updateProject } = useSelectedProject();
  const projectId = project?.id ?? null;

  const text = MODULE_TEXT[module];
  const [section = '', recordId] = pathname.split('/').slice(2);
  const step = (section || 'setup') as TestingStep;

  if (loading) {
    return <LoadingState title={`Loading ${text.title}`} />;
  }

  const steps: { step: TestingStep; label: string; hint: string }[] = [
    { step: 'setup', label: text.setup, hint: text.setupHint },
    { step: 'test-cases', label: 'Test Cases', hint: 'Generate and execute' },
    { step: 'execution', label: 'Execution', hint: 'Watch what ran' },
    { step: 'reports', label: 'Reports', hint: 'Results and bugs' },
  ];
  const isReports = step === 'reports' || step === 'bugs';

  return (
    <>
      <PageHeader
        title={text.title}
        actions={
          // A record page belongs to one project, so there is nothing to switch there.
          project &&
          !recordId && <ProjectPicker projects={projects} project={project} onSelect={selectProject} />
        }
      />

      {project && !recordId && (
        <nav aria-label="Kind of tests" className="wt-segmented mb-4 inline-flex gap-1 rounded-lg bg-slate-200/60 p-1">
          <TabLink to={testingPath('frontend', step, { projectId })} active={module === 'frontend'}>
            Website
          </TabLink>
          <TabLink to={testingPath('backend', step, { projectId })} active={module === 'backend'}>
            API
          </TabLink>
        </nav>
      )}

      {error && (
        <Notice tone="error" className="mb-5">
          {error}
        </Notice>
      )}

      {!project ? (
        !error && (
          <EmptyState
            title="No projects available"
            description="Create a project in the Projects module first."
            icon={module === 'frontend' ? <Globe className="h-5 w-5" /> : <Server className="h-5 w-5" />}
          />
        )
      ) : (
        <>
          <nav
            aria-label={`${text.title} steps`}
            className="wt-segmented wt-steps mb-5 flex items-center gap-1 overflow-x-auto rounded-xl border border-slate-200 bg-white p-1.5 shadow-sm shadow-slate-200/50"
          >
            {steps.map((s, index) => (
              <Fragment key={s.step}>
                {index > 0 && <ChevronRight className="wt-step-arrow h-4 w-4 shrink-0 text-slate-300" />}
                <StepLink
                  to={testingPath(module, s.step, { projectId })}
                  active={s.step === step || (s.step === 'reports' && isReports)}
                  number={index + 1}
                  label={s.label}
                  hint={s.hint}
                />
              </Fragment>
            ))}
          </nav>

          {isReports && !recordId && (
            <nav aria-label="Report types" className="wt-segmented mb-4 inline-flex gap-1 rounded-lg bg-slate-200/60 p-1">
              <TabLink to={testingPath(module, 'reports', { projectId })} active={step === 'reports'}>
                Execution Reports
              </TabLink>
              <TabLink to={testingPath(module, 'bugs', { projectId })} active={step === 'bugs'}>
                Bug Reports
              </TabLink>
            </nav>
          )}

          {/* Keyed by project: switching projects starts every step fresh. */}
          <Routes key={project.id}>
            <Route
              index
              element={
                module === 'frontend' ? (
                  <FrontendTestingPage project={project} onProjectUpdated={updateProject} />
                ) : (
                  <BackendTestingPage project={project} onProjectUpdated={updateProject} />
                )
              }
            />
            <Route path="test-cases" element={<TestCasesPage module={module} project={project} />} />
            <Route path="test-cases/:testCaseId" element={<TestCaseDetailPage />} />
            {/* Addresses from when approving was a step of its own. */}
            <Route
              path="approvals/*"
              element={<Navigate to={testingPath(module, 'test-cases', { projectId })} replace />}
            />
            <Route path="execution" element={<ExecutionsPage module={module} project={project} />} />
            <Route path="execution/batch/:batchNumber" element={<ExecutionDetailPage />} />
            <Route path="execution/:runId" element={<ExecutionDetailPage />} />
            <Route path="reports" element={<ExecutionReportsPage module={module} project={project} />} />
            <Route path="reports/:runId" element={<ExecutionReportDetailPage />} />
            <Route path="bugs" element={<ReportsPage module={module} project={project} />} />
            <Route path="bugs/:reportId" element={<BugDetailPage />} />
            <Route
              path="*"
              element={<Navigate to={testingPath(module, 'setup', { projectId })} replace />}
            />
          </Routes>
        </>
      )}
    </>
  );
}
