import { useEffect, useState } from 'react';
import { listAIModels, type AIModels } from '../../api/aiModels';
import { ProviderLogo } from '../settings/ProviderLogo';
import { SettingsBox, SettingsCard, SettingsPage, SettingsRow } from '../settings/SettingsParts';
import { Badge, LoadingState, Notice } from '../ui';

/** Which AI companies this server can use. The model itself is chosen per project. */
export function ModelOverview() {
  const [offer, setOffer] = useState<AIModels | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let left = false;
    listAIModels()
      .then((found) => !left && setOffer(found))
      .catch((err) => !left && setError(err instanceof Error ? err.message : 'The AI models could not be loaded.'));
    return () => {
      left = true;
    };
  }, []);

  if (error) return <Notice tone="error">{error}</Notice>;
  if (!offer) return <LoadingState title="Loading the AI models" />;
  const providers = [...new Set(offer.models.map((m) => m.provider))];
  return (
    <SettingsPage title="AI Models">
      <SettingsCard
        title="Automatic"
        text={
          offer.automatic.length > 0
            ? `Used while a project has no model of its own. Asks ${offer.automatic.join(', then ')}, and goes on to the next one when a service does not answer.`
            : 'No AI service is connected yet, so no tests can be written. Add a key to the .env file of the server and restart it.'
        }
        action={<Badge tone={offer.automatic.length > 0 ? 'green' : 'red'}>{offer.automatic.length > 0 ? 'Ready' : 'Not connected'}</Badge>}
      />
      <SettingsBox label="AI services">
        {providers.map((provider) => {
          const models = offer.models.filter((m) => m.provider === provider);
          const connected = models.some((m) => m.available);
          return (
            <SettingsRow
              key={provider}
              title={provider}
              text={
                <>
                  {models.map((m) => (m.free ? `${m.label} (free)` : m.label)).join(', ')}
                  {!connected && models[0].hint && <span className="mt-0.5 block">{models[0].hint}</span>}
                  {models.some((m) => m.free && m.available) && <span className="mt-0.5 block">Free models may keep your data for training.</span>}
                </>
              }
            >
              <span className="flex items-center gap-3">
                <ProviderLogo provider={provider} className="h-5 w-5 shrink-0" />
                <Badge tone={connected ? 'green' : 'neutral'}>{connected ? 'Connected' : 'Needs key'}</Badge>
              </span>
            </SettingsRow>
          );
        })}
      </SettingsBox>
      <p className="text-xs text-slate-500">Choose the model of a project in its chat, or under Projects, General. Keys stay on the server and are never shown here.</p>
    </SettingsPage>
  );
}
