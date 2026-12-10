export type IntegrationState = 'present' | 'unavailable' | 'offline_only' | 'blocked';

export interface IntegrationItem {
  id: string;
  name: string;
  version: string;
  state: IntegrationState;
  installed_versions: Record<string, string | null>;
  scope: string;
  limit: string;
}

export const stateLabels: Record<IntegrationState, string> = {
  present: 'Artifact present',
  unavailable: 'Unavailable',
  offline_only: 'Offline probe only',
  blocked: 'Blocked',
};

export function parseIntegrationInventory(payload: unknown): IntegrationItem[] {
  if (!payload || typeof payload !== 'object') throw new Error('Invalid integration response');
  const data = payload as Record<string, unknown>;
  if (data.status !== 'ok' || data.live_health_checked !== false || !Array.isArray(data.integrations)) {
    throw new Error('Invalid integration response');
  }
  const seen = new Set<string>();
  return data.integrations.map((raw: unknown) => {
    if (!raw || typeof raw !== 'object') throw new Error('Invalid integration entry');
    const item = raw as Record<string, unknown>;
    if (
      typeof item.id !== 'string' || seen.has(item.id) ||
      typeof item.name !== 'string' || typeof item.version !== 'string' ||
      typeof item.state !== 'string' || !Object.hasOwn(stateLabels, item.state) ||
      typeof item.scope !== 'string' || typeof item.limit !== 'string' ||
      !item.installed_versions || typeof item.installed_versions !== 'object' ||
      Array.isArray(item.installed_versions) ||
      !Object.values(item.installed_versions).every(v => v === null || typeof v === 'string')
    ) throw new Error('Invalid integration entry');
    seen.add(item.id);
    return item as unknown as IntegrationItem;
  });
}
