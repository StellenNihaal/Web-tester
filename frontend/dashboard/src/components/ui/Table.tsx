import type { ReactNode } from 'react';
import { EmptyState } from './Feedback';

export interface TableColumn<T> {
  key: string;
  header: ReactNode;
  className?: string;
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
}

export function DataTable<T>({
  columns,
  data,
  rowKey,
  emptyTitle = 'No records found',
  emptyDescription = 'Items will appear here once available.',
  flush = false,
}: DataTableProps<T>) {
  if (data.length === 0) {
    return <EmptyState title={emptyTitle} description={emptyDescription} flush={flush} />;
  }

  return (
    <div
      className={`wt-table-box overflow-x-auto bg-white ${
        flush ? 'rounded-b-xl' : 'rounded-xl border border-slate-200 shadow-sm shadow-slate-200/50'
      }`}
    >
      <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
        <thead className="wt-table-head bg-slate-50/80">
          <tr>
            {columns.map((col) => (
              <th
                key={col.key}
                scope="col"
                className={`px-4 py-2.5 text-xs font-semibold text-slate-500 ${col.className ?? ''}`}
              >
                {col.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100 bg-white">
          {data.map((row) => (
            <tr key={rowKey(row)} className="wt-table-row hover:bg-slate-50/80 transition-colors">
              {columns.map((col) => (
                <td key={col.key} className={`px-4 py-2.5 text-slate-700 ${col.className ?? ''}`}>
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
