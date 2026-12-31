import { useId, useState, type FormEvent } from 'react';
import type { Environment, EnvironmentPayload } from '../../api/environmentsApi';
import type { EnvironmentType } from '../../api/projects';
import { Button, Input, MoreOptions, Notice, Select } from '../ui';

const fieldsOf = (e: Environment | null) => ({
  name: e?.name ?? '',
  base_url: e?.base_url ?? '',
  environment_type: e?.environment_type ?? ('staging' as EnvironmentType),
  api_base_url: e?.api_base_url ?? '',
  swagger_url: e?.swagger_url ?? '',
  allowed_domains: e?.allowed_domains.join(', ') ?? '',
});

/** `environment` is null for a new one. */
export function EnvironmentForm({ environment, saving, onSave }: { environment: Environment | null; saving: boolean; onSave: (payload: EnvironmentPayload) => void }) {
  const id = useId(); // two of these forms can be on the page
  const [fields, setFields] = useState(() => fieldsOf(environment));
  const set = (change: Partial<typeof fields>) => setFields((now) => ({ ...now, ...change }));
  const changed = JSON.stringify(fields) !== JSON.stringify(fieldsOf(environment));
  const submit = (e: FormEvent) => {
    e.preventDefault();
    onSave({
      name: fields.name.trim(),
      base_url: fields.base_url.trim(),
      environment_type: fields.environment_type,
      api_base_url: fields.api_base_url.trim() || null,
      swagger_url: fields.swagger_url.trim() || null,
      allowed_domains: fields.allowed_domains.split(',').map((d) => d.trim()).filter(Boolean),
    });
  };
  return (
    <form onSubmit={submit} className="space-y-4">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <Input id={`${id}-name`} label="Environment name" required maxLength={60} placeholder="Staging" value={fields.name} onChange={(e) => set({ name: e.target.value })} />
        <Select
          id={`${id}-kind`} label="Kind of site"
          value={fields.environment_type}
          onChange={(e) => set({ environment_type: e.target.value as EnvironmentType })}
          options={[
            { value: 'staging', label: 'Staging' },
            { value: 'qa', label: 'QA' },
            { value: 'sandbox', label: 'Sandbox' },
            { value: 'production', label: 'Production (live)' },
          ]}
        />
      </div>
      <Input id={`${id}-url`} label="Website address" type="url" required placeholder="https://staging.example.com" value={fields.base_url} onChange={(e) => set({ base_url: e.target.value })} />
      <Notice tone={fields.environment_type === 'production' ? 'warning' : 'info'}>
        {fields.environment_type === 'production' ? 'This is the live site: tests that change data never run here.' : 'Tests that change data run here only after you confirm them.'}
      </Notice>
      <MoreOptions label="API and other addresses">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <Input id={`${id}-api`} label="API address" value={fields.api_base_url} onChange={(e) => set({ api_base_url: e.target.value })} />
          <Input id={`${id}-spec`} label="OpenAPI file" value={fields.swagger_url} onChange={(e) => set({ swagger_url: e.target.value })} />
          <Input id={`${id}-domains`} label="Allowed domains" hint="Separated by commas. The browser stays on these." value={fields.allowed_domains} onChange={(e) => set({ allowed_domains: e.target.value })} />
        </div>
      </MoreOptions>
      <div className="flex justify-end">
        <Button type="submit" loading={saving} disabled={!changed || !fields.name.trim() || !fields.base_url.trim()}>
          {environment ? 'Save' : 'Add'}
        </Button>
      </div>
    </form>
  );
}
