export type TestingModule = 'frontend' | 'backend';

/** The workflow steps of a testing module. `setup` is the module's first page. */
export type TestingStep = 'setup' | 'test-cases' | 'execution' | 'reports' | 'bugs';

export function moduleFromPath(pathname: string): TestingModule {
  return pathname.startsWith('/backend-testing') ? 'backend' : 'frontend';
}

/** Address of a step (or of one record inside it), e.g. /frontend-testing/execution/12?project=3 */
export function testingPath(
  module: string,
  step: TestingStep,
  options: { projectId?: number | null; id?: number; batch?: number } = {},
): string {
  let path = module === 'backend' ? '/backend-testing' : '/frontend-testing';
  if (step !== 'setup') path += `/${step}`;
  if (options.batch !== undefined) path += `/batch/${options.batch}`;
  if (options.id !== undefined) path += `/${options.id}`;
  return options.projectId ? `${path}?project=${options.projectId}` : path;
}
