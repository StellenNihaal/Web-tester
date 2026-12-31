import type { ProjectDraft } from '../../api/chatApi';
import { Card, CardBody, CardHeader, ChoiceTabs, Input, Select, Textarea } from '../ui';

const ENVIRONMENTS = [
  { value: '', label: 'Please choose' },
  { value: 'staging', label: 'Staging: a copy for testing' },
  { value: 'qa', label: 'QA: used by testers' },
  { value: 'sandbox', label: 'Sandbox or demo' },
  { value: 'production', label: 'Production: the live site' },
];

/** The proposed project. Nothing exists until the user creates it. */
export function DraftForm({ draft, onChange, showMissing }: { draft: ProjectDraft; onChange: (draft: ProjectDraft) => void; showMissing: boolean }) {
  const set = (values: Partial<ProjectDraft>) => onChange({ ...draft, ...values });
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader title="Project" description="Proposed. Not created yet." />
        <CardBody className="space-y-4">
          <Input label="Name" value={draft.name} maxLength={150} onChange={(e) => set({ name: e.target.value })} />
          <Input label="Website address" value={draft.base_url} onChange={(e) => set({ base_url: e.target.value })} />
          <div>
            <Select
              label="Which site is this?"
              value={draft.environment_type ?? ''}
              onChange={(e) => set({ environment_type: (e.target.value || null) as ProjectDraft['environment_type'] })}
              options={ENVIRONMENTS}
            />
            {showMissing && !draft.environment_type && (
              <p role="alert" className="mt-1.5 text-xs text-red-600">
                Choose this first. The address does not say whether real customers use the site.
              </p>
            )}
            <p className="mt-1.5 text-xs text-slate-500">On a live site, tests that change data never run.</p>
          </div>
          <Input
            label="API address (optional)"
            placeholder="https://api.example.com"
            value={draft.api_base_url ?? ''}
            onChange={(e) => set({ api_base_url: e.target.value })}
          />
        </CardBody>
      </Card>
      <Card>
        <CardHeader title="What to test" />
        <CardBody className="space-y-4">
          <div>
            <p className="mb-1.5 text-xs font-medium text-slate-700">Do people sign in?</p>
            <ChoiceTabs
              label="Do people sign in?"
              value={draft.sign_in}
              onChange={(sign_in) => set({ sign_in })}
              options={[
                { value: 'none', label: 'No, or test public pages only' },
                { value: 'account', label: 'Yes, I add a test account' },
              ]}
            />
          </div>
          <Textarea
            label="What matters most (optional)"
            rows={3}
            maxLength={2000}
            placeholder="For example: checkout with a coupon, and searching for a product"
            value={draft.focus ?? ''}
            onChange={(e) => set({ focus: e.target.value })}
          />
        </CardBody>
      </Card>
    </div>
  );
}
