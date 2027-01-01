export interface HealthStatus {
  status: string;
  app_name: string;
  environment: string;
  database: string;
  /** State of each part: database, redis, celery, playwright, storage. */
  components?: Record<string, string>;
  error?: string | null;
}

export async function fetchHealthStatus(): Promise<HealthStatus> {
  const response = await fetch('/api/health');
  const data = (await response.json()) as HealthStatus;

  if (!response.ok && !data.status) {
    throw new Error(`Health check failed with status ${response.status}`);
  }

  return data;
}
