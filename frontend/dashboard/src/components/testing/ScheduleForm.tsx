import { useState } from 'react';
import type { Project } from '../../api/projects';
import { createSchedule, updateSchedule, type ScheduleFields, type ScheduleFrequency, type TestSchedule } from '../../api/schedulesApi';
import { Button, Input, Modal, Notice, Select } from '../ui';
import { fieldsOf, WEEKDAYS } from './scheduleText';

const two = (n: number) => String(n).padStart(2, '0');

const NEW: ScheduleFields = {
  name: 'Nightly tests',
  frequency: 'daily',
  hour: 2,
  minute: 0,
  weekday: 0,
  day: 1,
  timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC',
  is_active: true,
};

/** Makes or changes a schedule. */
export function ScheduleForm({ schedule, projects, onClose, onSaved }: { schedule: TestSchedule | null; projects: Pick<Project, 'id' | 'name'>[]; onClose: () => void; onSaved: () => void }) {
  const [fields, setFields] = useState<ScheduleFields>(schedule ? fieldsOf(schedule) : NEW);
  const [projectId, setProjectId] = useState(schedule?.project_id ?? projects[0]?.id ?? 0);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const set = (values: Partial<ScheduleFields>) => setFields((prev) => ({ ...prev, ...values }));

  const save = async () => {
    if (!fields.name.trim()) {
      setError('Give the schedule a name.');
      return;
    }
    setSaving(true);
    setError(null);
    try {
      if (schedule) await updateSchedule(schedule.id, fields);
      else await createSchedule(projectId, fields);
      onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'The schedule could not be saved.');
      setSaving(false);
    }
  };

  return (
    <Modal
      open
      onClose={onClose}
      title={schedule ? 'Edit schedule' : 'New schedule'}
      description="Runs all approved tests of the project. Tests that change data are left out."
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={saving}>
            Cancel
          </Button>
          <Button onClick={() => void save()} loading={saving}>
            {schedule ? 'Save' : 'Create Schedule'}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        {error && <Notice tone="error">{error}</Notice>}
        <Input label="Name" value={fields.name} maxLength={120} onChange={(e) => set({ name: e.target.value })} />
        {!schedule && (
          <Select
            label="Project"
            value={String(projectId)}
            onChange={(e) => setProjectId(Number(e.target.value))}
            options={projects.map((p) => ({ value: String(p.id), label: p.name }))}
          />
        )}
        <div className="grid gap-4 sm:grid-cols-2">
          <Select
            label="How often"
            value={fields.frequency}
            onChange={(e) => set({ frequency: e.target.value as ScheduleFrequency })}
            options={[
              { value: 'hourly', label: 'Every hour' },
              { value: 'daily', label: 'Every day' },
              { value: 'weekly', label: 'Every week' },
              { value: 'monthly', label: 'Every month' },
            ]}
          />
          {fields.frequency === 'hourly' ? (
            <Input
              label="Minute"
              type="number"
              min={0}
              max={59}
              value={fields.minute}
              onChange={(e) => set({ minute: Math.min(59, Math.max(0, Number(e.target.value) || 0)) })}
            />
          ) : (
            <Input
              label="Time"
              type="time"
              value={`${two(fields.hour)}:${two(fields.minute)}`}
              onChange={(e) => {
                const [hour, minute] = e.target.value.split(':').map(Number);
                if (Number.isFinite(hour) && Number.isFinite(minute)) set({ hour, minute });
              }}
            />
          )}
          {fields.frequency === 'weekly' && (
            <Select
              label="Day of the week"
              value={String(fields.weekday)}
              onChange={(e) => set({ weekday: Number(e.target.value) })}
              options={WEEKDAYS.map((label, i) => ({ value: String(i), label }))}
            />
          )}
          {fields.frequency === 'monthly' && (
            <Select
              label="Day of the month"
              value={String(fields.day)}
              onChange={(e) => set({ day: Number(e.target.value) })}
              options={Array.from({ length: 28 }, (_, i) => ({ value: String(i + 1), label: String(i + 1) }))}
            />
          )}
        </div>
        {fields.frequency !== 'hourly' && <Input label="Time zone" value={fields.timezone} onChange={(e) => set({ timezone: e.target.value })} />}
      </div>
    </Modal>
  );
}
