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
  it('parses codemode, capability-wiki, and rizzo-flow inventory entries cleanly', () => {
    const agenticEntries = [
      {
        id: 'codemode', name: 'Codemode Gateway', version: 'local', state: 'present',
        installed_versions: {}, scope: 'MAGNITUDE_CODEMODE_URL loopback config check.',
        limit: 'Config/loopback check only; not live health.',
      },
      {
        id: 'capability-wiki', name: 'Agent Capability Wiki', version: 'local', state: 'offline_only',
        installed_versions: {}, scope: 'Skill discovery catalog.',
        limit: 'Routed via Codemode /orchestrate when enabled; no live health checked here.',
      },
      {
        id: 'rizzo-flow', name: 'Rizzo Flow (System One)', version: 'local', state: 'offline_only',
        installed_versions: {}, scope: 'Zero-token intent routing.',
        limit: 'Zero-token routing invoked by Codemode /orchestrate when enabled; fails open if offline.',
      },
    ];
    const parsed = parseIntegrationInventory({
      status: 'ok',
      live_health_checked: false,
      integrations: [item, ...agenticEntries],
    });
    expect(parsed.map(entry => entry.id)).toEqual(['pal', 'codemode', 'capability-wiki', 'rizzo-flow']);
    expect(parsed[1].state).toBe('present');
    expect(parsed[2].state).toBe('offline_only');
    expect(parsed[3].state).toBe('offline_only');
  });
});
