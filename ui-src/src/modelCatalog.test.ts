import { describe, expect, it } from 'vitest';
import { modelDetailRows, modelLoadAllowed, modelStatusLabel } from './modelCatalog';

describe('native model catalog', () => {
  it('distinguishes model limit, served context, declaration and estimation', () => {
    const rows = modelDetailRows({ id: 'm1', status: 'Unloaded', profile: {
      http_listed: true,
      cli: { maximum_context_tokens: 262144, served_context_tokens: 131072,
        capabilities: { tools: true, vision: false }, estimated_total_memory_bytes: 12000000000,
        estimated_performance: [{ context_tokens: 25000, tokens_per_second: 40.5 }] },
      http: { context_tokens: 131072, max_completion_tokens: 32768, supported_parameters: ['tools'] },
    } });
    expect(rows).toContainEqual({ label: 'Model context limit (CLI)', value: '262144 tokens' });
    expect(rows).toContainEqual({ label: 'Serving context (CLI assessment)', value: '131072 tokens' });
    expect(rows).toContainEqual({ label: 'Context (HTTP)', value: '131072 tokens' });
    expect(rows).toContainEqual({ label: 'Tool calls (declared)', value: 'Supported' });
    expect(rows).toContainEqual({ label: 'Vision (declared)', value: 'Not supported' });
    expect(rows).toContainEqual({ label: 'Structured output (declared)', value: 'Unknown' });
    expect(rows).toContainEqual({ label: 'Estimated total memory', value: '12.00 GB' });
    expect(rows).toContainEqual({ label: 'Estimated generation speed', value: '40.5 tok/s at 25000 tokens' });
    expect(rows).toContainEqual({ label: 'Max completion (HTTP)', value: '32768 tokens' });
  });

  it('does not infer capabilities from names or malformed metadata', () => {
    const rows = modelDetailRows({ id: 'tool-model', profile: { cli: {
      capabilities: { tools: 'true' }, maximum_context_tokens: true,
      estimated_total_memory_bytes: -3, estimated_performance: [{ context_tokens: 1, tokens_per_second: -5 }]
    }, http: { supported_parameters: ['tools', 1] } } });
    expect(rows).toContainEqual({ label: 'Tool calls (declared)', value: 'Unknown' });
    expect(rows.some(row => row.label === 'Model context limit (CLI)')).toBe(false);
    expect(rows.some(row => row.label === 'Estimated total memory')).toBe(false);
    expect(rows.some(row => row.label === 'Estimated generation speed')).toBe(false);
    expect(rows.some(row => row.label === 'Supported parameters (HTTP)')).toBe(false);
  });

  it('only offers load actions when status and catalog permit them', () => {
    expect(modelLoadAllowed({ id: 'm', status: 'Unloaded' })).toBe(true);
    expect(modelLoadAllowed({ id: 'm', status: 'Stopped' })).toBe(true);
    expect(modelLoadAllowed({ id: 'm', status: 'Unavailable' })).toBe(false);
    expect(modelLoadAllowed({ id: 'm', status: 'Unknown' })).toBe(false);
    expect(modelLoadAllowed({ id: 'm', status: 'Ready', profile: { http_listed: false } })).toBe(false);
    expect(modelStatusLabel({ id: 'm', status: 'Ready', profile: { http_listed: false } })).toBe('CLI Ready · absent from HTTP catalog');
  });
});
