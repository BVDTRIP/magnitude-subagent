import { describe, expect, it } from 'vitest';
import { parseIntegrationInventory, stateLabels } from './integrationInventory';

const item = {
  id: 'pal', name: 'PAL MCP', version: '9.8.2', state: 'offline_only',
  installed_versions: {}, scope: 'Offline probe', limit: 'No inference',
};
const response = { status: 'ok', live_health_checked: false, integrations: [item] };

describe('integration inventory', () => {
  it('distinguishes offline probe from artifact presence', () => {
    const [parsed] = parseIntegrationInventory(response);
    expect(parsed.state).toBe('offline_only');
    expect(stateLabels[parsed.state]).toBe('Offline probe only');
  });
  it('rejects invented or unsupported state labels', () => {
    expect(() => parseIntegrationInventory({...response, integrations: [{...item, state: 'ready'}]})).toThrow();
  });
  it('rejects duplicate IDs, malformed package versions, and live health claims', () => {
    expect(() => parseIntegrationInventory({...response, integrations: [item, item]})).toThrow();
    expect(() => parseIntegrationInventory({...response, integrations: [{...item, installed_versions: {foo: true}}]})).toThrow();
    expect(() => parseIntegrationInventory({...response, live_health_checked: true})).toThrow();
  });
});
