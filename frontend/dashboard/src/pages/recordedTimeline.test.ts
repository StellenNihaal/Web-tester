import { describe, expect, it } from 'vitest';
import type { ExecutionTestCaseResult } from '../api/reportsApi';
import { buildRecordedActionTimeline } from './ExecutionReportDetailPage';

const result = {
  test_type: 'frontend',
  execution_status: 'failed',
  related_target: '/notification-settings',
  test_steps: [
    { action: 'navigate', url: '/notification-settings' },
    { action: 'click', selector: 'div > button', target_description: 'Menu button' },
    { action: 'assert_url', url: '/whatsapp-integration' },
    { action: 'assert_title', expected_text: 'Whatsapp' },
  ],
  step_outcomes: ['passed', 'passed', 'failed', 'not_run'],
  explanation: 'The wrong page opened.',
  error_message: 'Expected URL ...',
  actual_result: 'Expected URL ...',
  ended_at: '2026-12-17T10:00:00Z',
} as unknown as ExecutionTestCaseResult;

describe('recorded action timeline', () => {
  it('marks the step that really failed and gives the reason once', () => {
    const items = buildRecordedActionTimeline(result);
    expect(items.map((i) => i.status)).toEqual(['passed', 'passed', 'failed', 'not run', 'failed']);
    expect(items.filter((i) => i.error || i.detail).map((i) => i.error)).toEqual(['The wrong page opened.']);
    expect(items[4].label).toBe('Test finished: failed');
  });

  it('shows what the tool decided by itself', () => {
    const items = buildRecordedActionTimeline({ ...result, step_notes: ['', 'A pop-up was in the way.', '', ''] });
    expect(items[1].detail).toBe('A pop-up was in the way.');
  });

  it('does not blame the first step when nothing was recorded', () => {
    const items = buildRecordedActionTimeline({ ...result, step_outcomes: [] });
    expect(items[0].status).toBe('info');
  });
});
