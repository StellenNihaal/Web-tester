import { useLocation } from 'react-router-dom';
import type { TestCaseRecord } from '../../api/testGeneration';
import { plainTitle } from '../testing/grouping';
import { TAB_NAMES, type DetailsTab } from './DetailsPanel';
import type { Panel, Place } from './usePanel';

export interface PlaceIds {
  run?: number | null;
  test?: number | null;
  bug?: number | null;
}

/** The address of a tab of a project. From inside a conversation the tab opens next to it. */
export function placeAddress(projectId: number, tab: DetailsTab, ids: PlaceIds = {}, pathname = ''): string {
  const query = new URLSearchParams({ tab });
  for (const name of ['run', 'test', 'bug'] as const) {
    const id = ids[name];
    if (id) query.set(name, String(id));
  }
  return /^\/chat\/\d+/.test(pathname) ? `${pathname}?${query}` : `/?project=${projectId}&${query}`;
}

/** Addresses of the tabs of a project, as seen from the page that is open. */
export function usePlaces(projectId: number) {
  const { pathname } = useLocation();
  return (tab: DetailsTab, ids?: PlaceIds) => placeAddress(projectId, tab, ids, pathname);
}

/** What an address asks for; null when it names no tab, or leaves out what the tab shows. */
export function placeIn(params: URLSearchParams): Place | null {
  const tab = params.get('tab') as DetailsTab | null;
  if (!tab || !TAB_NAMES.includes(tab)) return null;
  const id = (name: string, tabs: DetailsTab[]) => (tabs.includes(tab) ? Number(params.get(name)) || null : null);
  const place: Place = { tab, runId: id('run', ['runs', 'test', 'report']), testId: id('test', ['test', 'case']), bugId: id('bug', ['bugs']) };
  const incomplete = (tab === 'test' && !(place.runId && place.testId)) || (tab === 'case' && !place.testId) || (tab === 'report' && !place.runId);
  return incomplete ? null : place;
}

/** Names of the tabs that show one record. */
export function tabTitles(panel: Panel, tests: TestCaseRecord[]): Partial<Record<DetailsTab, string>> {
  const title = (tab: DetailsTab) => {
    const test = tests.find((t) => t.id === panel.last(tab)?.testId);
    return test && plainTitle(test.title);
  };
  const test = title('test');
  const edited = title('case');
  const run = panel.last('report')?.runId;
  return { test, case: edited && `Plan: ${edited}`, report: run ? `Report of run #${run}` : undefined };
}
