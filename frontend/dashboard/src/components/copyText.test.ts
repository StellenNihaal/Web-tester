import { afterEach, describe, expect, it, vi } from 'vitest';
import { copyText } from './copyText';

describe('copyText', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    Reflect.deleteProperty(document, 'execCommand');
  });

  it('copies where the browser offers no clipboard, and leaves nothing on the page', async () => {
    vi.stubGlobal('navigator', {});
    let copied = '';
    Object.assign(document, { execCommand: () => ((copied = (document.activeElement as HTMLTextAreaElement).value), true) });
    await copyText('Fix this:\n1. Login');
    expect(copied).toBe('Fix this:\n1. Login');
    expect(document.querySelector('textarea')).toBeNull();
  });

  it('says so when the browser refuses both ways', async () => {
    vi.stubGlobal('navigator', { clipboard: { writeText: () => Promise.reject(new Error('no')) } });
    Object.assign(document, { execCommand: () => false });
    await expect(copyText('x')).rejects.toThrow();
  });
});
