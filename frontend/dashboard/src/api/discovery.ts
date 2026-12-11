export interface ProjectItem {
  id: number;
  name: string;
  base_url: string;
  api_base_url?: string | null;
  swagger_url?: string | null;
}

export interface DiscoveredEndpoint {
  id: number;
  project_id: number;
  source: string;
  method: string;
  path: string;
  full_url: string;
  summary?: string | null;
  auth_required: boolean;
  is_destructive: boolean;
  request_schema?: Record<string, unknown> | null;
  response_schema?: Record<string, unknown> | null;
  headers_template?: Record<string, string> | null;
  discovered_at: string;
}

export interface ApiDiscoveryResult {
  project_id: number;
  source: string;
  endpoints_discovered: number;
  endpoints: DiscoveredEndpoint[];
}

export async function fetchProjects(): Promise<ProjectItem[]> {
  const res = await fetch('/api/api/v1/projects');
  if (!res.ok) {
    throw new Error(`Failed to load projects (${res.status})`);
  }
  return (await res.json()) as ProjectItem[];
}

export async function fetchDiscoveredEndpoints(
  projectId: number,
  methodFilter?: string,
  sourceFilter?: string,
): Promise<DiscoveredEndpoint[]> {
  const params = new URLSearchParams();
  if (methodFilter) params.set('method', methodFilter);
  if (sourceFilter) params.set('source', sourceFilter);
  const qs = params.toString() ? `?${params.toString()}` : '';
  const res = await fetch(`/api/api/v1/projects/${projectId}/backend/endpoints${qs}`);
  if (!res.ok) {
    throw new Error(`Failed to load discovered endpoints (${res.status})`);
  }
  return (await res.json()) as DiscoveredEndpoint[];
}

export async function importOpenApiSpec(
  projectId: number,
  payload: { swagger_url?: string; spec_content?: string },
): Promise<ApiDiscoveryResult> {
  const res = await fetch(`/api/api/v1/projects/${projectId}/backend/discover/openapi`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data?.error?.message || `OpenAPI import failed (${res.status})`);
  }
  return data as ApiDiscoveryResult;
}

export async function importPostmanCollection(
  projectId: number,
  collectionJson: Record<string, unknown>,
): Promise<ApiDiscoveryResult> {
  const res = await fetch(`/api/api/v1/projects/${projectId}/backend/discover/postman`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ collection_json: collectionJson }),
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data?.error?.message || `Postman import failed (${res.status})`);
  }
  return data as ApiDiscoveryResult;
}
