import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { formatDate, formatDateTime, localToApiDate } from './dateTime';

describe('times follow the clock of this computer', () => {
  beforeEach(() => void vi.stubEnv('TZ', 'Asia/Kolkata'));
  afterEach(() => void vi.unstubAllEnvs());

  it('reads API times as UTC, with or without a time zone', () => {
    const expected = new Date(Date.UTC(2026, 11, 16, 9, 2, 25)).toLocaleString();
    expect(expected).toContain('2:32:25');
    expect(formatDateTime('2026-12-16T09:02:25.133193')).toBe(expected);
    expect(formatDateTime('2026-12-16T09:02:25Z')).toBe(expected);
    expect(formatDateTime('2026-12-16T14:32:25+05:30')).toBe(expected);
    expect(formatDate('2026-12-16T20:00:00')).toContain('17');
    expect(formatDateTime(null)).toBe('—');
  });

  it('filters by the local day', () => {
    expect(localToApiDate('2026-12-16', '00:00:00')).toBe('2026-12-15T18:30:00');
    expect(localToApiDate('2026-12-16', '23:59:59')).toBe('2026-12-16T18:29:59');
  });
});
