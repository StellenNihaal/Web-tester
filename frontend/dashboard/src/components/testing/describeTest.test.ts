import { describe, expect, it } from 'vitest';

import { describeRequest, describeStep } from './describeTest';

describe('describeStep', () => {
  it.each([
    [{ action: 'navigate', url: '/staff/create' }, 'Open the page /staff/create'],
    [{ action: 'navigate', url: '/' }, 'Open the home page'],
    [{ action: 'fill', selector: 'input[wire\\:model="username"]', value: 'qa{{UNIQUE}}' }, 'Type “qa(new number)” in “username” field'],
    [{ action: 'fill', selector: 'input[name="password"]', value: '{{AUTH_PASSWORD}}' }, 'Type the saved password in “password” field'],
    [{ action: 'fill', selector: '#name', value: '' }, 'Leave “name” empty'],
    [{ action: 'select', selector: 'select[wire\\:model\\.live="filterRole"]', value: 'Admin' }, 'Choose “Admin” in “filter role” list'],
    [{ action: 'click', selector: '#bulkDeleteBtn' }, 'Click “bulk delete”'],
    [{ action: 'click', selector: 'button:has-text("Save changes")' }, 'Click “Save changes” button'],
    [{ action: 'click', selector: 'form > div:nth-of-type(17) > button' }, 'Click a button on the page'],
    [{ action: 'click', selector: 'form > button', target_description: 'Save button' }, 'Click the Save button'],
    [{ action: 'assert_visible', selector: 'body' }, 'Check that the page is shown'],
    [{ action: 'assert_text', selector: 'body', expected_text: 'QA 1' }, 'Check that the page shows “QA 1”'],
    [{ action: 'assert_title', expected_text: 'Qwaiting' }, 'Check that the browser tab says “Qwaiting”'],
    [{ action: 'assert_url', url: '/staff' }, 'Check that you are on the page /staff'],
    [{ action: 'open_menu', description: 'Open the main menu' }, 'Open the main menu'],
  ])('%j', (step, sentence) => {
    expect(describeStep(step)).toBe(sentence);
  });
});

it('describes a backend test without its code', () => {
  expect(
    describeRequest(
      { method: 'POST', path: '/users', body: { first_name: 'Ann' } },
      { expected_status_codes: [201, 422], required_json_keys: ['user_id'], max_response_time_ms: 3000 },
    ),
  ).toEqual([
    'Send new data to /users',
    'Send these details: first name',
    'Check that the answer is: success (201) or request refused (422)',
    'Check that the answer contains: user id',
    'Check that the answer comes within 3 second(s)',
  ]);
});
