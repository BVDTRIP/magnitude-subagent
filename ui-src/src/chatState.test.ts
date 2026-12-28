import { describe, expect, it, vi } from 'vitest';
import {
  isTerminalCancellationResult,
  classifyDownloadFileOutcome,
  classifyToolPayloadOutcome,
  createCompletedTurn,
  createPartialTurn,
  computeNextPollDelayMs,
  deriveComposerStatus,
  extractResultPayload,
  formatConnectError,
  formatLiveRunDescription,
  mergeCompletedTurn,
  parseChildResults,
  resolveInitialColorMode,
  resolveTargetSessionId,
  restoreDraftOnFailure,
  shouldClearErrorOnPayloadOutcome,
  shortModel,
  summarizeArgsTarget,
  toggleConversationExportSelection,
  triggerIdleSync,
  updateConversationExportSelection,
  type SessionSummary,
  type Turn,
} from './chatState';

describe('toggleConversationExportSelection', () => {
  it('adds and removes a conversation ID without duplicates', () => {
    expect(toggleConversationExportSelection([], 'c1', true)).toEqual(['c1']);
    expect(toggleConversationExportSelection(['c1'], 'c1', true)).toEqual(['c1']);
    expect(toggleConversationExportSelection(['c1', 'c2'], 'c1', false)).toEqual(['c2']);
  });

  it('updates from CheckboxList values while preserving the 100 item cap and removing unchecked values', () => {
    const selected = Array.from({ length: 100 }, (_, i) => `c${i + 1}`);
    expect(updateConversationExportSelection(selected, ['c1', 'c101'])).toEqual(['c1', 'c101']);
    const capped = updateConversationExportSelection(selected, [...selected, 'c101']);
    expect(capped).toEqual(selected);
    expect(updateConversationExportSelection(selected, selected.slice(1))).toEqual(selected.slice(1));
  });

  it('keeps conversations after the hundredth visible while limiting selection to 100', () => {
    const sessions = Array.from({ length: 125 }, (_, i) => ({
      conversation_id: `c${i + 1}`,
      turn_count: 1,
    }));
    const visibleIds = sessions.filter(session => (session.turn_count ?? 0) > 0).map(session => session.conversation_id);
    expect(visibleIds).toHaveLength(125);
    const selected = visibleIds.slice(0, 100).reduce(
      (ids, id) => toggleConversationExportSelection(ids, id, true),
      [] as string[],
    );
    expect(selected).toHaveLength(100);
    const reduced = selected.slice(1);
    expect(updateConversationExportSelection(reduced, [...reduced, 'c125'])).toEqual(
      [...reduced, 'c125'],
    );
  });
});

describe('classifyDownloadFileOutcome', () => {
  it('maps isError true to failed instead of an unproven cancellation and succeeds otherwise', () => {
    expect(classifyDownloadFileOutcome({ isError: true })).toBe('failed');
    expect(classifyDownloadFileOutcome({ isError: false })).toBe('success');
    expect(classifyDownloadFileOutcome({})).toBe('success');
  });
});

describe('resolveTargetSessionId', () => {
  const s1: SessionSummary = { conversation_id: 'c1' };
  const s2: SessionSummary = { conversation_id: 'c2' };

  it('returns null when user is in a new chat draft and keepSelected is true', () => {
    expect(
      resolveTargetSessionId({
        keepSelected: true,
        isNewChatDraft: true,
        currentSelectedId: null,
        sessions: [s1],
      }),
    ).toBeNull();
  });

  it('selects the first session when keepSelected is false and not a new chat draft', () => {
    expect(
      resolveTargetSessionId({
        keepSelected: false,
        isNewChatDraft: false,
        currentSelectedId: null,
        sessions: [s1],
      }),
    ).toBe('c1');
  });

  it('falls back to the first session when currentSelectedId no longer exists', () => {
    expect(
      resolveTargetSessionId({
        keepSelected: true,
        isNewChatDraft: false,
        currentSelectedId: 'deleted-id',
        sessions: [s1],
      }),
    ).toBe('c1');
  });

  it('keeps currentSelectedId when it still exists in sessions', () => {
    expect(
      resolveTargetSessionId({
        keepSelected: true,
        isNewChatDraft: false,
        currentSelectedId: 'c2',
        sessions: [s1, s2],
      }),
    ).toBe('c2');
  });

  it('returns null when sessions list is empty', () => {
    expect(
      resolveTargetSessionId({
        keepSelected: true,
        isNewChatDraft: false,
        currentSelectedId: 'c1',
        sessions: [],
      }),
    ).toBeNull();
  });
});

describe('mergeCompletedTurn', () => {
  const turn1: Turn = { prompt: 'hello', text: 'world', model: 'm1' };
  const turn2: Turn = { prompt: 'next', text: 'reply', model: 'm1' };

  it('appends completed turn to empty transcript', () => {
    expect(mergeCompletedTurn([], turn1)).toEqual([turn1]);
  });

  it('appends completed turn without wiping existing transcript', () => {
    const prev = [turn1];
    const next = mergeCompletedTurn(prev, turn2);
    expect(next).toEqual([turn1, turn2]);
    expect(prev).toEqual([turn1]);
  });

  it('deduplicates when the last turn has identical prompt and text', () => {
    const prev = [turn1, turn2];
    const duplicate: Turn = { prompt: 'next', text: 'reply', elapsed_seconds: 1.2 };
    const next = mergeCompletedTurn(prev, duplicate);
    expect(next).toEqual([turn1, turn2]);
    expect(next).toBe(prev);
  });
});

describe('classifyToolPayloadOutcome', () => {
  it('classifies magnitude_chat view payload', () => {
    expect(classifyToolPayloadOutcome({ view: 'magnitude_chat' })).toBe('view');
  });

  it('classifies running status', () => {
    expect(classifyToolPayloadOutcome({ status: 'running', task_id: 't1' })).toBe('running');
  });

  it('classifies completed status', () => {
    expect(classifyToolPayloadOutcome({ status: 'completed', text: 'ok' })).toBe('completed');
  });

  it('classifies failed, error, busy, and cancelled as error', () => {
    expect(classifyToolPayloadOutcome({ status: 'failed' })).toBe('error');
    expect(classifyToolPayloadOutcome({ status: 'error' })).toBe('error');
    expect(classifyToolPayloadOutcome({ status: 'busy' })).toBe('error');
    expect(classifyToolPayloadOutcome({ status: 'cancelled' })).toBe('error');
  });

  it('returns unknown for null, empty object, or unrecognized status', () => {
    expect(classifyToolPayloadOutcome(null)).toBe('unknown');
    expect(classifyToolPayloadOutcome({})).toBe('unknown');
    expect(classifyToolPayloadOutcome({ status: 'queued' })).toBe('unknown');
  });
});

describe('createPartialTurn', () => {
  it('keeps partial text and valid tool calls, marking unspecified calls as errors', () => {
    expect(
      createPartialTurn('Summarize the files', {
        text: 'I found two files before the task failed.',
        model: 'local-model',
        tool_calls: [
          { name: 'view_file', args: { path: 'README.md' } },
          { name: 'search', status: 'complete', args: { query: 'docs' } },
          { name: 7, args: {} },
          null,
        ],
        child_results: [{
          trajectory_id: 'child-1',
          parent_trajectory_id: 'parent-1',
          text: 'Subagent progress',
          status: 'incomplete',
        }],
      }),
    ).toEqual({
      prompt: 'Summarize the files',
      text: 'I found two files before the task failed.',
      model: 'local-model',
      sandbox_active: undefined,
      elapsed_seconds: undefined,
      tool_calls: [
        { name: 'view_file', args: { path: 'README.md' }, status: 'error' },
        { name: 'search', args: { query: 'docs' }, status: 'complete' },
      ],
      child_results: [{
        trajectory_id: 'child-1',
        parent_trajectory_id: 'parent-1',
        text: 'Subagent progress',
        status: 'incomplete',
      }],
    });
  });

  it('uses safe defaults for malformed partial payload fields', () => {
    expect(createPartialTurn(null, { text: { html: '<script>' }, tool_calls: 'invalid' })).toEqual({
      prompt: '(delegated prompt)',
      text: '',
      tool_calls: [],
      model: undefined,
      sandbox_active: undefined,
      elapsed_seconds: undefined,
      child_results: [],
    });
  });
});

describe('parseChildResults', () => {
  it('keeps labeled child results and drops malformed entries', () => {
    expect(
      parseChildResults([
        {
          trajectory_id: 'child-1',
          parent_trajectory_id: 'parent-1',
          text: '**Finished**',
          status: 'completed',
          unsafe_html: '<script>ignored</script>',
        },
        { trajectory_id: 'child-2', text: 'Stopped early', status: 'incomplete' },
        { trajectory_id: 'child-3', text: 'Unknown state', status: 'failed' },
        null,
      ]),
    ).toEqual([
      {
        trajectory_id: 'child-1',
        parent_trajectory_id: 'parent-1',
        text: '**Finished**',
        status: 'completed',
      },
      {
        trajectory_id: 'child-2',
        parent_trajectory_id: undefined,
        text: 'Stopped early',
        status: 'incomplete',
      },
    ]);
  });
});

describe('extractResultPayload', () => {
  it('prefers structuredContent when present as an object', () => {
    const result = {
      structuredContent: { status: 'ok', count: 2 },
      content: [{ type: 'text', text: '{"status":"ignored"}' }],
    };
    expect(extractResultPayload(result)).toEqual({ status: 'ok', count: 2 });
  });

  it('parses JSON from the first text content item', () => {
    const result = {
      content: [
        { type: 'image', data: 'abc' },
        { type: 'text', text: '{"status":"completed","text":"done"}' },
      ],
    };
    expect(extractResultPayload(result)).toEqual({ status: 'completed', text: 'done' });
  });

  it('falls back to { text } on malformed JSON', () => {
    const result = {
      content: [{ type: 'text', text: 'plain text error' }],
    };
    expect(extractResultPayload(result)).toEqual({ text: 'plain text error' });
  });

  it('returns null for empty or invalid input', () => {
    expect(extractResultPayload(null)).toBeNull();
    expect(extractResultPayload(undefined)).toBeNull();
    expect(extractResultPayload({})).toBeNull();
    expect(extractResultPayload({ content: [] })).toBeNull();
  });
});

describe('shortModel', () => {
  it('returns No model for nullish or empty values', () => {
    expect(shortModel(undefined)).toBe('No model');
    expect(shortModel(null)).toBe('No model');
    expect(shortModel('')).toBe('No model');
  });

  it('strips repo prefix and .gguf extension case-insensitively', () => {
    expect(shortModel('bartowski/Qwen2.5-Coder-7B-Instruct-Q4_K_M.GGUF')).toBe(
      'Qwen2.5-Coder-7B-Instruct-Q4_K_M',
    );
  });

  it('truncates names longer than 42 characters', () => {
    const longName = 'org/' + 'a'.repeat(50) + '.gguf';
    expect(shortModel(longName)).toBe('a'.repeat(42));
  });
});

describe('summarizeArgsTarget', () => {
  it('returns empty string for missing or empty args', () => {
    expect(summarizeArgsTarget(undefined)).toBe('');
    expect(summarizeArgsTarget({})).toBe('');
  });

  it('picks priority target keys and skips blank values', () => {
    expect(
      summarizeArgsTarget({
        file_path: '   ',
        path: 'src/chatState.ts',
        query: 'ignored',
      }),
    ).toBe('src/chatState.ts');
  });

  it('truncates target strings longer than 64 characters from the left', () => {
    const longPath = '/very/long/path/' + 'x'.repeat(70);
    const result = summarizeArgsTarget({ file_path: longPath });
    expect(result.length).toBe(64);
    expect(result.startsWith('...')).toBe(true);
    expect(result.endsWith(longPath.slice(-61))).toBe(true);
  });

  it('falls back to comma-separated keys when no priority key matches', () => {
    expect(summarizeArgsTarget({ foo: 1, bar: true })).toBe('foo, bar');
  });
});

describe('formatLiveRunDescription', () => {
  it('formats model, elapsed time, last event, and plural tool count', () => {
    expect(
      formatLiveRunDescription({
        model: 'org/Qwen2.5-Coder-7B.gguf',
        activeModel: 'fallback',
        elapsedSeconds: 12.34,
        lastActivitySecondsAgo: 3,
        toolCallCount: 4,
      }),
    ).toBe('Qwen2.5-Coder-7B · 12.3s · last event 3s ago · 4 tools');
  });

  it('uses singular label for one tool call and falls back to activeModel', () => {
    expect(
      formatLiveRunDescription({
        model: null,
        activeModel: 'org/Llama-3.gguf',
        elapsedSeconds: 2,
        toolCallCount: 1,
      }),
    ).toBe('Llama-3 · 2.0s · 1 tool');
  });

  it('omits tool count when zero and omits last event when absent', () => {
    expect(
      formatLiveRunDescription({
        model: '',
        activeModel: '',
        elapsedSeconds: 0.5,
        toolCallCount: 0,
      }),
    ).toBe('No model · 0.5s');
  });
});

describe('restoreDraftOnFailure', () => {
  it('restores failedMessage when currentDraft is empty or whitespace', () => {
    expect(restoreDraftOnFailure('', 'Explain this diff')).toBe('Explain this diff');
    expect(restoreDraftOnFailure('   \n\t ', 'Explain this diff')).toBe('Explain this diff');
  });

  it('preserves currentDraft when the user has already started typing', () => {
    expect(restoreDraftOnFailure('New prompt in progress', 'Old failed prompt')).toBe(
      'New prompt in progress',
    );
  });

  it('returns currentDraft unchanged when failedMessage is blank or nullish', () => {
    expect(restoreDraftOnFailure('', '')).toBe('');
    expect(restoreDraftOnFailure('', '   ')).toBe('');
    expect(restoreDraftOnFailure('', null)).toBe('');
    expect(restoreDraftOnFailure('', undefined)).toBe('');
  });
});

describe('deriveComposerStatus', () => {
  it('returns error status with errorText when Magnitude is offline', () => {
    expect(
      deriveComposerStatus({
        magnitudeStatus: 'error',
        switchingModel: false,
        errorText: 'Connection refused on port 11434',
      }),
    ).toEqual({
      type: 'error',
      message: 'Connection refused on port 11434',
    });
  });

  it('returns fallback offline error message when errorText is null or blank', () => {
    expect(
      deriveComposerStatus({
        magnitudeStatus: 'error',
        switchingModel: false,
        errorText: null,
      }),
    ).toEqual({
      type: 'error',
      message: 'Magnitude service is offline. Start Magnitude and refresh.',
    });

    expect(
      deriveComposerStatus({
        magnitudeStatus: 'error',
        switchingModel: false,
        errorText: '   ',
      }),
    ).toEqual({
      type: 'error',
      message: 'Magnitude service is offline. Start Magnitude and refresh.',
    });
  });

  it('prioritizes offline error over switchingModel', () => {
    expect(
      deriveComposerStatus({
        magnitudeStatus: 'error',
        switchingModel: true,
        errorText: 'Daemon unreachable',
      }),
    ).toEqual({
      type: 'error',
      message: 'Daemon unreachable',
    });
  });

  it('returns warning status while switching models', () => {
    expect(
      deriveComposerStatus({
        magnitudeStatus: 'ok',
        switchingModel: true,
        errorText: null,
      }),
    ).toEqual({
      type: 'warning',
      message: 'Switching local model... composer will resume once loaded.',
    });
  });

  it('returns undefined when online and not switching models', () => {
    expect(
      deriveComposerStatus({
        magnitudeStatus: 'ok',
        switchingModel: false,
        errorText: null,
      }),
    ).toBeUndefined();

    expect(
      deriveComposerStatus({
        magnitudeStatus: 'loading',
        switchingModel: false,
        errorText: 'Transient send error',
      }),
    ).toBeUndefined();
  });
});

describe('computeNextPollDelayMs', () => {
  it('applies exponential backoff for 0, 1, and 2 consecutive errors', () => {
    expect(computeNextPollDelayMs(0)).toBe(2000);
    expect(computeNextPollDelayMs(1)).toBe(4000);
    expect(computeNextPollDelayMs(2)).toBe(8000);
  });

  it('returns null when consecutive errors reach or exceed default maxRetries (3)', () => {
    expect(computeNextPollDelayMs(3)).toBeNull();
    expect(computeNextPollDelayMs(4)).toBeNull();
    expect(computeNextPollDelayMs(10)).toBeNull();
  });

  it('respects a custom maxRetries bound', () => {
    expect(computeNextPollDelayMs(0, 0)).toBeNull();
    expect(computeNextPollDelayMs(0, 1)).toBe(2000);
    expect(computeNextPollDelayMs(1, 1)).toBeNull();
    expect(computeNextPollDelayMs(3, 5)).toBe(16000);
    expect(computeNextPollDelayMs(4, 5)).toBe(32000);
    expect(computeNextPollDelayMs(5, 5)).toBeNull();
  });

  it('clamps negative error counts to 0 and floors fractional values', () => {
    expect(computeNextPollDelayMs(-2)).toBe(2000);
    expect(computeNextPollDelayMs(1.9)).toBe(4000);
  });
});

describe('resolveInitialColorMode', () => {
  it('prefers documentElement.dataset.theme when light or dark', () => {
    expect(
      resolveInitialColorMode({
        documentElement: {
          dataset: { theme: 'dark' },
          style: { colorScheme: 'light' },
        },
      }),
    ).toBe('dark');

    expect(
      resolveInitialColorMode({
        documentElement: {
          dataset: { theme: ' LIGHT ' },
        },
      }),
    ).toBe('light');
  });

  it('falls back to documentElement.style.colorScheme when dataset.theme is absent or unknown', () => {
    expect(
      resolveInitialColorMode({
        documentElement: {
          dataset: { theme: 'auto' },
          style: { colorScheme: 'dark' },
        },
      }),
    ).toBe('dark');

    expect(
      resolveInitialColorMode({
        documentElement: {
          style: { colorScheme: 'light' },
        },
      }),
    ).toBe('light');
  });

  it('defaults to system when document or theme values are absent or unrecognized', () => {
    expect(resolveInitialColorMode(null)).toBe('system');
    expect(resolveInitialColorMode({ documentElement: null })).toBe('system');
    expect(
      resolveInitialColorMode({
        documentElement: {
          dataset: { theme: 'high-contrast' },
          style: { colorScheme: 'light dark' },
        },
      }),
    ).toBe('system');
  });
});

describe('formatConnectError', () => {
  it('formats Error instances with their trimmed message', () => {
    expect(formatConnectError(new Error('  Transport closed  '))).toBe(
      'Failed to connect to Magnitude host: Transport closed',
    );
  });

  it('formats non-empty strings and other values', () => {
    expect(formatConnectError('Handshake timeout')).toBe(
      'Failed to connect to Magnitude host: Handshake timeout',
    );
    expect(formatConnectError(503)).toBe('Failed to connect to Magnitude host: 503');
  });

  it('returns actionable fallback message for empty or nullish errors', () => {
    const fallback = 'Failed to connect to Magnitude host. Reload the panel to retry.';
    expect(formatConnectError(new Error('   '))).toBe(fallback);
    expect(formatConnectError('')).toBe(fallback);
    expect(formatConnectError(null)).toBe(fallback);
    expect(formatConnectError(undefined)).toBe(fallback);
  });
});

describe('isTerminalCancellationResult', () => {
  it('only treats terminal task states as authoritative for the prompt', () => {
    for (const status of ['cancelled', 'completed', 'failed']) {
      expect(isTerminalCancellationResult({ status })).toBe(true);
    }
    for (const status of ['running', 'busy', 'not_found', 'error']) {
      expect(isTerminalCancellationResult({ status })).toBe(false);
    }
    expect(isTerminalCancellationResult(null)).toBe(false);
  });
});

describe('createCompletedTurn', () => {
  it('preserves child_results and turn metadata on completed payload', () => {
    expect(
      createCompletedTurn('Delegate analysis', {
        text: 'Final summary',
        model: 'local-model',
        sandbox_active: true,
        elapsed_seconds: 2.5,
        tool_calls: [{ name: 'invoke_subagent', args: { role: 'researcher' } }],
        child_results: [
          {
            trajectory_id: 'child-1',
            parent_trajectory_id: 'root-1',
            text: 'Findings from child',
            status: 'completed',
          },
        ],
      }),
    ).toEqual({
      prompt: 'Delegate analysis',
      text: 'Final summary',
      model: 'local-model',
      sandbox_active: true,
      elapsed_seconds: 2.5,
      tool_calls: [{ name: 'invoke_subagent', args: { role: 'researcher' } }],
      child_results: [
        {
          trajectory_id: 'child-1',
          parent_trajectory_id: 'root-1',
          text: 'Findings from child',
          status: 'completed',
        },
      ],
    });
  });

  it('defaults child_results and tool_calls to empty arrays when absent', () => {
    expect(createCompletedTurn(null, { text: 'Done' })).toEqual({
      prompt: '(delegated prompt)',
      text: 'Done',
      tool_calls: [],
      child_results: [],
      model: undefined,
      sandbox_active: undefined,
      elapsed_seconds: undefined,
    });
  });
});

describe('shouldClearErrorOnPayloadOutcome', () => {
  it('does not clear errorText on routine running poll ticks', () => {
    expect(shouldClearErrorOnPayloadOutcome('running')).toBe(false);
    expect(shouldClearErrorOnPayloadOutcome('error')).toBe(false);
    expect(shouldClearErrorOnPayloadOutcome('unknown')).toBe(false);
    expect(shouldClearErrorOnPayloadOutcome('view')).toBe(true);
    expect(shouldClearErrorOnPayloadOutcome('completed')).toBe(true);
  });
});

describe('triggerIdleSync', () => {
  it('calls refreshSessions(true, false) only when visible and idle (not loading full transcript)', () => {
    const refreshSessions = vi.fn();
    expect(
      triggerIdleSync(
        { visibilityState: 'visible', runningTaskId: null, sending: false, switchingModel: false },
        refreshSessions,
      ),
    ).toBe(true);
    expect(refreshSessions).toHaveBeenCalledTimes(1);
    expect(refreshSessions).toHaveBeenCalledWith(true, false);

    refreshSessions.mockClear();
    expect(
      triggerIdleSync(
        { visibilityState: 'hidden', runningTaskId: null, sending: false, switchingModel: false },
        refreshSessions,
      ),
    ).toBe(false);
    expect(
      triggerIdleSync(
        { visibilityState: 'visible', runningTaskId: 'task-1', sending: false, switchingModel: false },
        refreshSessions,
      ),
    ).toBe(false);
    expect(
      triggerIdleSync(
        { visibilityState: 'visible', runningTaskId: null, sending: true, switchingModel: false },
        refreshSessions,
      ),
    ).toBe(false);
    expect(
      triggerIdleSync(
        { visibilityState: 'visible', runningTaskId: null, sending: false, switchingModel: true },
        refreshSessions,
      ),
    ).toBe(false);
    expect(refreshSessions).not.toHaveBeenCalled();
  });
});
