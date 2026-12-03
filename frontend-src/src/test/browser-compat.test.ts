import { afterEach, describe, expect, it, vi } from 'vitest';
import { copyTextToClipboard, generateRequestId } from '../utils/browser';

const UUID_V4_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

describe('browser non-HTTPS compatibility utils', () => {
  const originalCryptoDescriptor = Object.getOwnPropertyDescriptor(globalThis, 'crypto');
  const originalClipboardDescriptor = Object.getOwnPropertyDescriptor(navigator, 'clipboard');
  const originalExecCommand = document.execCommand;

  afterEach(() => {
    if (originalCryptoDescriptor) {
      Object.defineProperty(globalThis, 'crypto', originalCryptoDescriptor);
    }
    if (originalClipboardDescriptor) {
      Object.defineProperty(navigator, 'clipboard', originalClipboardDescriptor);
    } else {
      delete (navigator as unknown as Record<string, unknown>).clipboard;
    }
    document.execCommand = originalExecCommand;
    vi.restoreAllMocks();
  });

  it('uses crypto.randomUUID when available', () => {
    const fixed = '11111111-2222-4333-8444-555555555555';
    Object.defineProperty(globalThis, 'crypto', {
      configurable: true,
      value: { randomUUID: vi.fn(() => fixed) },
    });
    expect(generateRequestId()).toBe(fixed);
  });

  it('falls back to crypto.getRandomValues in HTTP insecure context', () => {
    Object.defineProperty(globalThis, 'crypto', {
      configurable: true,
      value: {
        randomUUID: undefined,
        getRandomValues: (arr: Uint8Array) => {
          for (let i = 0; i < arr.length; i += 1) arr[i] = (i * 17 + 3) & 0xff;
          return arr;
        },
      },
    });
    const id = generateRequestId();
    expect(id).toMatch(UUID_V4_RE);
  });

  it('falls back safely when global crypto is absent', () => {
    Object.defineProperty(globalThis, 'crypto', {
      configurable: true,
      value: undefined,
    });
    const id1 = generateRequestId();
    const id2 = generateRequestId();
    expect(id1).toMatch(UUID_V4_RE);
    expect(id2).toMatch(UUID_V4_RE);
  });

  it('falls back to execCommand copy when navigator.clipboard is unavailable', async () => {
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: undefined,
    });
    const execSpy = vi.fn(() => true);
    document.execCommand = execSpy;

    const ok = await copyTextToClipboard('hello boxpilot');
    expect(ok).toBe(true);
    expect(execSpy).toHaveBeenCalledWith('copy');
  });
});
