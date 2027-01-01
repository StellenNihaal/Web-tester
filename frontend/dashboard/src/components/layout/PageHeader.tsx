import type { ReactNode } from 'react';

export interface PageHeaderProps {
  title: string;
  description?: string;
  badge?: ReactNode;
  actions?: ReactNode;
  /** A heading inside a page that already has its own title. */
  section?: boolean;
}

export function PageHeader({ title, description, badge, actions, section = false }: PageHeaderProps) {
  const Heading = section ? 'h2' : 'h1';
  return (
    // It also stands in a narrow side panel: its own width decides, not that of the window.
    <div className={`@container ${section ? 'mb-4' : 'mb-5'}`}>
    <div className="flex flex-col gap-3 @2xl:flex-row @2xl:items-center @2xl:justify-between">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
          <Heading
            className={`wt-page-title font-semibold tracking-tight text-slate-900 ${
              section ? 'text-lg' : 'text-xl sm:text-[1.6rem] sm:leading-8'
            }`}
          >
            {title}
          </Heading>
          {badge}
        </div>
        {description && <p className="mt-1 text-sm text-slate-500">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2 @2xl:justify-end @4xl:shrink-0">{actions}</div>}
    </div>
    </div>
  );
}
