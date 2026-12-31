import type { ReactNode } from 'react';
import { EmptyState } from './Feedback';

export interface TableColumn<T> {
  key: string;
  header: ReactNode;
  className?: string;
  /** Stays in view while the table is scrolled sideways (the name of each row). */
  sticky?: boolean;
  render: (row: T) => ReactNode;
}

export interface DataTableProps<T> {
  columns: TableColumn<T>[];
  data: T[];
  rowKey: (row: T) => string | number;
  emptyTitle?: string;
  emptyDescription?: string;
  /** Inside a card the table needs no border of its own. */
  flush?: boolean;
  /** The table scrolls in a box this high, so its sideways scrollbar is always in view (e.g. 'calc(100vh - 12rem)'). */
  maxHeight?: string;
  /** Extra classes of a row, such as the highlight of a test that is running. */
  rowClassName?: (row: T) => string;
}

export function DataTable<T>({
  columns,
  data,
  rowKey,
  emptyTitle = 'No records found',
  emptyDescription = 'Items will appear here once available.',
  flush = false,
  maxHeight,
  rowClassName,
}: DataTableProps<T>) {
  if (data.length === 0) {
    return <EmptyState title={emptyTitle} description={emptyDescription} flush={flush} />;
  }

  return (
    <div
      className={`wt-table-box ${maxHeight ? 'overflow-auto' : 'overflow-x-auto'} bg-white ${
        flush ? 'rounded-b-xl' : 'rounded-xl border border-slate-200 shadow-sm shadow-slate-200/50'
      }`}
      style={maxHeight ? { maxHeight } : undefined}
    >
      <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
        <thead className={`wt-table-head bg-slate-50 ${maxHeight ? 'sticky top-0 z-20' : ''}`}>
          <tr>
            {columns.map((col) => (
              <th
                key={col.key}
                scope="col"
                className={`px-4 py-2.5 text-xs font-semibold text-slate-500 ${col.sticky ? 'wt-sticky-col sticky left-0 z-10 bg-slate-50' : ''} ${col.className ?? ''}`}
              >
                {col.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100 bg-white">
          {data.map((row) => (
            <tr
              key={rowKey(row)}
              className={`wt-table-row group hover:bg-slate-50/80 transition-colors ${rowClassName?.(row) ?? ''}`}
            >
              {columns.map((col) => (
                <td
                  key={col.key}
                  className={`px-4 py-2.5 text-slate-700 ${col.sticky ? 'wt-sticky-col sticky left-0 z-10 bg-white group-hover:bg-slate-50' : ''} ${col.className ?? ''}`}
                >
                  {col.render(row)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
