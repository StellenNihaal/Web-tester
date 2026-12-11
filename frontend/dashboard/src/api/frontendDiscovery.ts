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
  requires_auth: boolean;
  http_status: number | null;
  interactive_elements: {
    meta_description?: string | null;
    forms?: DiscoveredForm[];
    standalone_inputs?: DiscoveredFormField[];
    buttons?: DiscoveredButton[];
    link_count?: number;
  };
  navigation_links: string[];
  discovered_at: string;
}

export interface FrontendDiscoverResponse {
  project_id: number;
  pages_discovered: number;
  pages: DiscoveredPage[];
}

export interface FrontendAuthProfileSummary {
  id: number;
  name: string;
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

export function listDiscoveredPages(projectId: number): Promise<DiscoveredPage[]> {
  return apiRequest<DiscoveredPage[]>(`/api/v1/projects/${projectId}/frontend/pages`);
}

export function listFrontendAuthProfiles(
  projectId: number,
): Promise<FrontendAuthProfileSummary[]> {
  return apiRequest<FrontendAuthProfileSummary[]>(
    `/api/v1/projects/${projectId}/auth-profiles?module_type=frontend`,
  );
}
