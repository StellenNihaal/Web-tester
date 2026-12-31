import type { ScheduleFields, TestSchedule } from '../../api/schedulesApi';

export const WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
const two = (n: number) => String(n).padStart(2, '0');

/** "Every day at 02:00 (Europe/Berlin)" */
export function scheduleText(s: ScheduleFields): string {
  const time = `${two(s.hour)}:${two(s.minute)} (${s.timezone})`;
  switch (s.frequency) {
    case 'hourly':
      return `Every hour at minute ${two(s.minute)}`;
    case 'daily':
      return `Every day at ${time}`;
    case 'weekly':
      return `Every ${WEEKDAYS[s.weekday]} at ${time}`;
    case 'monthly':
      return `On day ${s.day} of every month at ${time}`;
  }
}

export function fieldsOf(s: TestSchedule): ScheduleFields {
  const { name, frequency, hour, minute, weekday, day, timezone, is_active } = s;
  return { name, frequency, hour, minute, weekday, day, timezone, is_active };
}
