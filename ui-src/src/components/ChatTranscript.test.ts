import { afterEach, describe, expect, it, vi } from 'vitest';
import { copyTextToClipboard, formatTurnMetadataFooter } from './ChatTranscript';

describe('formatTurnMetadataFooter', () => {
  it('formats short model name and elapsed seconds', () => {
    expect(
      formatTurnMetadataFooter({
        model: 'bartowski/Qwen2.5-Coder-7B.gguf',
        elapsed_seconds: 3.4,
      }),
    ).toBe('Qwen2.5-Coder-7B · 3.4s');
  });

  it('formats only model when elapsed_seconds is absent', () => {
    expect(formatTurnMetadataFooter({ model: 'org/Llama-3.gguf' })).toBe('Llama-3');
  });

  it('formats only elapsed seconds when model is absent', () => {
    expect(formatTurnMetadataFooter({ elapsed_seconds: 0 })).toBe('0s');
  });

  it('returns empty string when neither model nor elapsed_seconds is present', () => {
    expect(formatTurnMetadataFooter({})).toBe('');
  });
});

describe('copyTextToClipboard', () => {
  const originalNavigator = globalThis.navigator;

  afterEach(() => {
    Object.defineProperty(globalThis, 'navigator', {
      value: originalNavigator,
      configurable: true,
    });
    vi.restoreAllMocks();
  });

  it('returns false for empty text', async () => {
    expect(await copyTextToClipboard('')).toBe(false);
  });

  it('uses navigator.clipboard.writeText when available', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(globalThis, 'navigator', {
      value: { clipboard: { writeText } },
      configurable: true,
    });

    expect(await copyTextToClipboard('hello magnitude')).toBe(true);
    expect(writeText).toHaveBeenCalledWith('hello magnitude');
  });

  it('returns false gracefully when clipboard rejects and no document exists', async () => {
    const writeText = vi.fn().mockRejectedValue(new Error('denied'));
    Object.defineProperty(globalThis, 'navigator', {
      value: { clipboard: { writeText } },
      configurable: true,
    });

    expect(await copyTextToClipboard('fallback text')).toBe(false);
  });
});
