import { useCallback, useEffect, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { fetchHealthStatus, type HealthStatus } from '../../api/health';
import { SettingsBox, SettingsPage, SettingsRow } from '../settings/SettingsParts';
import { Badge, Button, LoadingState, Notice } from '../ui';

/** The parts that GET /health checks, and what each one is needed for. */
const PARTS: { key: string; title: string; text: string; good: string }[] = [
  { key: 'database', title: 'Database', text: 'Keeps projects, tests and results.', good: 'connected' },
  { key: 'redis', title: 'Job queue', text: 'Hands explorations and test runs to the test worker.', good: 'connected' },
  { key: 'celery', title: 'Test worker', text: 'Explores websites and runs the tests.', good: 'connected' },
  { key: 'playwright', title: 'Test browser', text: 'Opens your website during a test.', good: 'available' },
  { key: 'storage', title: 'File storage', text: 'Keeps screenshots, videos and reports.', good: 'writable' },
];

function State({ part, value }: { part: string; value: string | undefined }) {
  const good = PARTS.find((p) => p.key === part)?.good;
  if (value === undefined || value === 'unknown') return <Badge>Unknown</Badge>;
  if (value === good) return <Badge tone="green">Working</Badge>;
  return <Badge tone="red">Not working</Badge>;
}

export function SystemStatus() {
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [failed, setFailed] = useState(false);
  const [checking, setChecking] = useState(true);

  const check = useCallback(async () => {
    setChecking(true);
    try {
      setHealth(await fetchHealthStatus());
      setFailed(false);
    } catch {
      setFailed(true);
    } finally {
      setChecking(false);
    }
  }, []);
  useEffect(() => {
    void check();
  }, [check]);

  if (!health && !failed) return <LoadingState title="Checking the system" />;
  const parts: Record<string, string | undefined> = { database: health?.database, ...health?.components };
  return (
    <SettingsPage title="System Status">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-slate-500">If tests do not start, look here first.</p>
        <Button size="sm" variant="secondary" loading={checking} icon={<RefreshCw className="h-3.5 w-3.5" />} onClick={() => void check()}>
          Check Again
        </Button>
      </div>
      {failed ? (
        <Notice tone="error">The server does not answer. Start it, then check again.</Notice>
      ) : (
        <>
          {parts.celery === 'no_workers_or_unavailable' && (
            <Notice tone="warning">The test worker is not running, so new tests wait. Start the worker, then check again.</Notice>
          )}
          <SettingsBox label="System Status">
            {PARTS.map((p) => (
              <SettingsRow key={p.key} title={p.title} text={p.text}>
                <State part={p.key} value={parts[p.key]} />
              </SettingsRow>
            ))}
          </SettingsBox>
        </>
      )}
    </SettingsPage>
  );
}
