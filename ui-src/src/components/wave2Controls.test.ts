import { describe, expect, it } from 'vitest';
import { parseSamplingHint } from './PersonaEditor';
import { buildSaveMemoryArgs } from './ProjectMemoryPanel';
import {
  buildDecideApprovalArgs,
  buildRewindCheckpointArgs,
  buildRunWorkflowChainArgs,
  validateWorkflowPresetDraft,
  type WorkflowChainRunResult,
  type WorkflowChainStepResult,
} from './WorkspacePanel';

describe('parseSamplingHint', () => {
  it('accepts empty strings as null', () => {
    expect(parseSamplingHint('   ', { label: 'Temperature', low: 0, high: 2, allowLow: true })).toEqual({
      ok: true,
      value: null,
    });
  });

  it('validates inclusive temperature bounds 0..2', () => {
    expect(parseSamplingHint('0', { label: 'Temperature', low: 0, high: 2, allowLow: true })).toEqual({
      ok: true,
      value: 0,
    });
    expect(parseSamplingHint('2', { label: 'Temperature', low: 0, high: 2, allowLow: true })).toEqual({
      ok: true,
      value: 2,
    });
    expect(parseSamplingHint('-0.1', { label: 'Temperature', low: 0, high: 2, allowLow: true }).ok).toBe(false);
    expect(parseSamplingHint('2.1', { label: 'Temperature', low: 0, high: 2, allowLow: true }).ok).toBe(false);
  });

  it('validates exclusive-low top_p bounds (0, 1]', () => {
    expect(parseSamplingHint('0', { label: 'Top-p', low: 0, high: 1, allowLow: false }).ok).toBe(false);
    expect(parseSamplingHint('0.95', { label: 'Top-p', low: 0, high: 1, allowLow: false })).toEqual({
      ok: true,
      value: 0.95,
    });
    expect(parseSamplingHint('1', { label: 'Top-p', low: 0, high: 1, allowLow: false })).toEqual({
      ok: true,
      value: 1,
    });
    expect(parseSamplingHint('NaN', { label: 'Top-p', low: 0, high: 1, allowLow: false }).ok).toBe(false);
    expect(parseSamplingHint('Infinity', { label: 'Top-p', low: 0, high: 1, allowLow: false }).ok).toBe(false);
  });
});

describe('buildSaveMemoryArgs', () => {
  const draft = { id: '', title: 'Auth flow', content: 'Uses JWT', source: 'chat' };

  it('attaches selectedConversationId when present', () => {
    expect(buildSaveMemoryArgs(' C:\\repo ', draft, 'conv-123')).toEqual({
      workspace: 'C:\\repo',
      title: 'Auth flow',
      content: 'Uses JWT',
      source: 'chat',
      source_conversation_id: 'conv-123',
    });
  });

  it('preserves existing draft source_conversation_id over null selection', () => {
    expect(
      buildSaveMemoryArgs('C:\\repo', { ...draft, id: 'mem-1', source_conversation_id: 'conv-old' }, null),
    ).toEqual({
      workspace: 'C:\\repo',
      title: 'Auth flow',
      content: 'Uses JWT',
      source: 'chat',
      memory_id: 'mem-1',
      source_conversation_id: 'conv-old',
    });
  });

  it('omits source_conversation_id when absent', () => {
    expect(buildSaveMemoryArgs('C:\\repo', draft, null)).not.toHaveProperty('source_conversation_id');
  });
});

describe('validateWorkflowPresetDraft', () => {
  it('accepts valid preset draft and normalizes fields', () => {
    expect(
      validateWorkflowPresetDraft({
        name: ' Code review ',
        engine: 'agent',
        mode: 'readonly',
        personaId: 'custom-1',
        promptTemplate: ' Review: {prompt} ',
        maxModelCalls: '15',
      }),
    ).toEqual({
      ok: true,
      args: {
        name: 'Code review',
        engine: 'agent',
        mode: 'readonly',
        prompt_template: 'Review: {prompt}',
        persona_id: 'custom-1',
        max_model_calls: 15,
      },
    });
  });

  it('rejects out-of-range or non-integer max_model_calls and blank names', () => {
    expect(
      validateWorkflowPresetDraft({
        name: '   ',
        engine: 'deepagents',
        mode: 'chat',
        personaId: null,
        promptTemplate: '{prompt}',
        maxModelCalls: '20',
      }).ok,
    ).toBe(false);

    expect(
      validateWorkflowPresetDraft({
        name: 'Valid',
        engine: 'mcp_agent',
        mode: 'chat',
        personaId: null,
        promptTemplate: '{prompt}',
        maxModelCalls: '101',
      }).ok,
    ).toBe(false);

    expect(
      validateWorkflowPresetDraft({
        name: 'Valid',
        engine: 'mcp_agent',
        mode: 'chat',
        personaId: null,
        promptTemplate: '{prompt}',
        maxModelCalls: '12.5',
      }).ok,
    ).toBe(false);
  });
});

describe('buildDecideApprovalArgs', () => {
  it('trims non-empty reason and omits blank reason', () => {
    expect(buildDecideApprovalArgs('appr-1', 'approve', '  verified diff  ')).toEqual({
      request_id: 'appr-1',
      decision: 'approve',
      reason: 'verified diff',
    });
    expect(buildDecideApprovalArgs('appr-2', 'deny', '   ')).toEqual({
      request_id: 'appr-2',
      decision: 'deny',
    });
  });
});

describe('buildRewindCheckpointArgs', () => {
  it('builds dry-run and destructive rewind arguments', () => {
    expect(buildRewindCheckpointArgs('cp-123', true)).toEqual({
      checkpoint_id: 'cp-123',
      dry_run: true,
    });
    expect(buildRewindCheckpointArgs('cp-123', false)).toEqual({
      checkpoint_id: 'cp-123',
      dry_run: false,
    });
  });
});

describe('buildRunWorkflowChainArgs', () => {
  it('parses valid JSON object with string values and trims workspace', () => {
    expect(
      buildRunWorkflowChainArgs('chain-1', ' { "topic": "auth", "branch": "main" } ', '  C:\\repo  '),
    ).toEqual({
      ok: true,
      args: {
        chain_id: 'chain-1',
        variables: { topic: 'auth', branch: 'main' },
        workspace: 'C:\\repo',
      },
    });
  });

  it('defaults empty or whitespace variables JSON to {} and omits blank workspace', () => {
    expect(buildRunWorkflowChainArgs('chain-2', '   ', '   ')).toEqual({
      ok: true,
      args: {
        chain_id: 'chain-2',
        variables: {},
      },
    });
    expect(buildRunWorkflowChainArgs('chain-3', '')).toEqual({
      ok: true,
      args: {
        chain_id: 'chain-3',
        variables: {},
      },
    });
  });

  it('rejects non-object JSON payloads such as arrays, primitives, or null', () => {
    expect(buildRunWorkflowChainArgs('chain-1', '[1, 2]').ok).toBe(false);
    expect(buildRunWorkflowChainArgs('chain-1', 'null').ok).toBe(false);
    expect(buildRunWorkflowChainArgs('chain-1', '"hello"').ok).toBe(false);
    expect(buildRunWorkflowChainArgs('chain-1', '42').ok).toBe(false);
  });

  it('rejects objects with non-string values', () => {
    expect(buildRunWorkflowChainArgs('chain-1', '{"count": 2}').ok).toBe(false);
    expect(buildRunWorkflowChainArgs('chain-1', '{"ok": true}').ok).toBe(false);
    expect(buildRunWorkflowChainArgs('chain-1', '{"nested": {}}').ok).toBe(false);
    expect(buildRunWorkflowChainArgs('chain-1', '{"empty": null}').ok).toBe(false);
  });

  it('rejects invalid JSON syntax', () => {
    const res = buildRunWorkflowChainArgs('chain-1', '{not valid json');
    expect(res.ok).toBe(false);
    if (!res.ok) {
      expect(res.error.length).toBeGreaterThan(0);
    }
  });
});

describe('WorkflowChainStepResult schema alignment', () => {
  it('types backend tool_name on step results and failedStepId on run result', () => {
    const step: WorkflowChainStepResult = {
      step_id: 's1',
      type: 'tool',
      status: 'ok',
      tool_name: 'repo_map',
      output: '{}',
    };
    const run: WorkflowChainRunResult = {
      chainId: 'chain-1',
      chainName: 'Map',
      status: 'failed',
      stepsExecuted: 1,
      results: [step],
      lastOutput: '',
      failedStepId: 's2',
    };
    expect(step.tool_name).toBe('repo_map');
    expect(run.failedStepId).toBe('s2');
  });
});
