import { apiRequest } from './client';

export interface FrontendDiscoverPayload {
  start_url?: string;
  max_depth: number;
  max_pages: number;
  timeout_ms: number;
  browser: 'chromium';
  viewport_width: number;
  viewport_height: number;
}

export interface DiscoveredFormField {
  tag: string;
  type: string;
  name: string | null;
  id: string | null;
  placeholder: string | null;
  required: boolean;
  aria_label: string | null;
}

export interface DiscoveredForm {
  index: number;
  id: string | null;
  name: string | null;
  action: string | null;
  method: string;
  fields: DiscoveredFormField[];
}

export interface DiscoveredButton {
  tag: string;
  type: string | null;
  id: string | null;
  name: string | null;
  text: string;
  aria_label: string | null;
  disabled: boolean;
}

export interface DiscoveredPage {
  id: number;
  project_id: number;
  url: string;
  route_path: string;
  title: string | null;
  category?: string;
  requires_auth: boolean;
  http_status: number | null;
  interactive_elements: {
    meta_description?: string | null;
    forms?: DiscoveredForm[];
    standalone_inputs?: DiscoveredFormField[];
    buttons?: DiscoveredButton[];
    link_count?: number;
    /** "authenticated": only a signed-in user can open the page. */
    access?: 'public' | 'authenticated';
  };
  navigation_links: string[];
  discovered_at: string;
}

/** Whether the page opens only after logging in. A login page itself opens for everyone. */
export function needsLogin(page: DiscoveredPage): boolean {
  return (
    page.interactive_elements?.access === 'authenticated' ||
    page.http_status === 401 ||
    page.http_status === 403
  );
}

export interface FrontendDiscoverResponse {
  project_id: number;
  pages_discovered: number;
  pages: DiscoveredPage[];
}

export interface FrontendAuthProfileSummary {
  id: number;
  name: string;
  module_type?: string;
  auth_type: string;
  login_url: string | null;
}

export function discoverFrontendPages(
  projectId: number,
  payload: FrontendDiscoverPayload,
): Promise<FrontendDiscoverResponse> {
  return apiRequest<FrontendDiscoverResponse>(
    `/api/v1/projects/${projectId}/frontend/discover`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  );
}

/** Pages of one crawl batch; without a batch, the pages of the newest crawl. */
export function listDiscoveredPages(
  projectId: number,
  crawlBatchId?: number | null,
): Promise<DiscoveredPage[]> {
  const query = crawlBatchId ? `?crawl_batch_id=${crawlBatchId}` : '';
  return apiRequest<DiscoveredPage[]>(`/api/v1/projects/${projectId}/frontend/pages${query}`);
}

export function listFrontendAuthProfiles(
  projectId: number,
): Promise<FrontendAuthProfileSummary[]> {
  return apiRequest<FrontendAuthProfileSummary[]>(
    `/api/v1/projects/${projectId}/auth-profiles?module_type=frontend`,
  );
}
