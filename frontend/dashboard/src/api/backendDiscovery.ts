import { apiRequest } from './client';

export interface DiscoveredEndpoint {
  id: number;
  project_id: number;
  source: 'openapi' | 'postman' | 'browser_network' | 'manual';
  method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE' | 'OPTIONS' | 'HEAD';
  path: string;
  full_url: string;
  summary: string | null;
  auth_required: boolean;
  is_destructive: boolean;
  request_schema: {
    parameters?: Array<{
      name?: string;
      in?: string;
      required?: boolean;
      schema?: Record<string, unknown>;
    }>;
    body?: Record<string, unknown>;
  } | null;
  response_schema: Record<string, unknown> | null;
  headers_template: Record<string, string> | null;
  discovered_at: string;
}

export interface ApiDiscoveryResponse {
  project_id: number;
  source: string;
  endpoints_discovered: number;
  endpoints: DiscoveredEndpoint[];
}

export function listDiscoveredEndpoints(
  projectId: number,
  filters?: { method?: string; source?: string },
): Promise<DiscoveredEndpoint[]> {
  const params = new URLSearchParams();
  if (filters?.method) params.set('method', filters.method);
  if (filters?.source) params.set('source', filters.source);
  const qs = params.toString() ? `?${params.toString()}` : '';
  return apiRequest<DiscoveredEndpoint[]>(
    `/api/v1/projects/${projectId}/backend/endpoints${qs}`,
  );
}

export function importOpenApiSpec(
  projectId: number,
  payload: { swagger_url?: string; spec_content?: string },
): Promise<ApiDiscoveryResponse> {
  return apiRequest<ApiDiscoveryResponse>(
    `/api/v1/projects/${projectId}/backend/discover/openapi`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  );
}

export function importPostmanCollection(
  projectId: number,
  collectionJson: Record<string, unknown>,
): Promise<ApiDiscoveryResponse> {
  return apiRequest<ApiDiscoveryResponse>(
    `/api/v1/projects/${projectId}/backend/discover/postman`,
    {
      method: 'POST',
      body: JSON.stringify({ collection_json: collectionJson }),
    },
  );
}

export function captureBrowserNetwork(
  projectId: number,
  payload: {
    start_url?: string;
    max_depth: number;
    max_pages: number;
    timeout_ms: number;
  },
): Promise<ApiDiscoveryResponse> {
  return apiRequest<ApiDiscoveryResponse>(
    `/api/v1/projects/${projectId}/backend/discover/browser-network`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  );
}
