import { afterEach, describe, expect, it, vi } from 'vitest';

import { apiRequest } from './client';

describe('apiRequest', () => {
  afterEach(() => vi.restoreAllMocks());

  it('says which field was refused, without repeating what was typed', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue({
      ok: false,
      status: 422,
      headers: new Headers({ 'content-type': 'application/json' }),
      json: async () => ({
        error: {
          code: 'VALIDATION_ERROR',
          message: 'Request validation failed',
          details: [{ loc: ['body', 'focus'], msg: 'String is too long', input: 'typed text' }],
        },
      }),
    } as Response);
    await expect(apiRequest('/api/v1/x')).rejects.toThrow(
      /^Request validation failed \(focus: String is too long\)$/,
    );
  });
});
