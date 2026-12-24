import { Eye } from 'lucide-react';
import { needsLogin, type DiscoveredPage } from '../../api/frontendDiscovery';
import { Badge, Button, GroupSection } from '../ui';
import { groupByCategory, pageCategoryLabel } from './grouping';

// One grid for the heading and every row, so the columns line up across the groups.
const COLUMNS = 'md:grid md:grid-cols-[minmax(0,2fr)_8.5rem_minmax(0,1.3fr)_6.5rem] md:items-center md:gap-4';

function count(n: number, one: string, many: string): string | null {
  return n > 0 ? `${n} ${n === 1 ? one : many}` : null;
}

/** What a test can use on the page, in plain words: "1 form · 3 buttons". */
export function pageContents(page: DiscoveredPage): string {
  const elements = page.interactive_elements ?? {};
  const parts = [
    count(elements.forms?.length ?? 0, 'form', 'forms'),
    count(elements.buttons?.length ?? 0, 'button', 'buttons'),
    count(page.navigation_links?.length ?? 0, 'link', 'links'),
  ].filter(Boolean);
  return parts.length > 0 ? parts.join(' · ') : 'Nothing to click';
}

function PageRow({ page, onInspect }: { page: DiscoveredPage; onInspect: (page: DiscoveredPage) => void }) {
  const status = page.http_status;
  const broken = status !== null && status >= 400;
  return (
    <li className={`relative flex flex-col gap-2 px-4 py-3 transition-colors hover:bg-slate-50/70 ${COLUMNS}`}>
      <div className="min-w-0 pr-24 md:pr-0" title={page.url}>
        <div className="flex min-w-0 items-center gap-2">
          <span className="truncate font-medium text-slate-900">{page.route_path}</span>
          {broken && <Badge tone="red">Error {status}</Badge>}
          {status === null && <Badge tone="neutral">Not opened</Badge>}
        </div>
        <div className="truncate text-xs text-slate-500">{page.title || 'Untitled'}</div>
      </div>
      <div className="flex flex-wrap items-center gap-2 md:block">
        <Badge tone={needsLogin(page) ? 'amber' : 'blue'}>{needsLogin(page) ? 'Needs login' : 'Public'}</Badge>
        <span className="text-xs text-slate-500 md:hidden">{pageContents(page)}</span>
      </div>
      <div className="hidden text-xs text-slate-600 md:block">{pageContents(page)}</div>
      <div className="absolute right-2 top-2.5 md:static md:text-right">
        <Button variant="ghost" size="sm" icon={<Eye className="h-3.5 w-3.5" />} onClick={() => onInspect(page)}>
          Inspect
        </Button>
      </div>
    </li>
  );
}

export interface DiscoveredPageListProps {
  pages: DiscoveredPage[];
  /** Unfolds every group, as after a search: what was found must be in sight. */
  unfolded: boolean;
  /** Changes when another crawl is shown, so its groups start folded or unfolded again. */
  listKey: string;
  onInspect: (page: DiscoveredPage) => void;
}

/** The pages of a crawl, grouped by what kind of page they are, in columns that line up. */
export function DiscoveredPageList({ pages, unfolded, listKey, onInspect }: DiscoveredPageListProps) {
  const groups = groupByCategory(pages, (p) => p.category ?? 'other');
  if (groups.length === 0) {
    return null;
  }
  return (
    <div className="space-y-2.5">
      <div
        aria-hidden="true"
        className={`hidden px-[17px] text-[11px] font-semibold uppercase tracking-wide text-slate-400 md:grid ${COLUMNS}`}
      >
        <span>Page</span>
        <span>Access</span>
        <span>On the page</span>
        <span />
      </div>
      {groups.map((group) => (
        <GroupSection
          // Long lists start folded; searching or filtering unfolds what was found.
          key={`${listKey}-${group.category}-${unfolded}`}
          label={pageCategoryLabel(group.category)}
          count={group.items.length}
          defaultOpen={unfolded || pages.length <= 12}
        >
          <ul className="divide-y divide-slate-100 text-sm">
            {group.items.map((page) => (
              <PageRow key={page.id} page={page} onInspect={onInspect} />
            ))}
          </ul>
        </GroupSection>
      ))}
    </div>
  );
}
