import { useEffect, useState } from 'react';
import { Badge } from '@astryxdesign/core/Badge';
import { Button } from '@astryxdesign/core/Button';
import { HStack, VStack } from '@astryxdesign/core/Layout';
import { Heading, Text } from '@astryxdesign/core/Text';
import { parseIntegrationInventory, stateLabels, type IntegrationItem } from '../integrationInventory';

interface Props {
  load: () => Promise<unknown>;
}

export function IntegrationsPanel({ load }: Props) {
  const [items, setItems] = useState<IntegrationItem[]>([]);
  const [revision, setRevision] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);

  useEffect(() => {
    let current = true;
    setLoading(true);
    setError(false);
    setItems([]);
    void load().then(parseIntegrationInventory).then(
      result => { if (current) { setItems(result); setLoading(false); } },
      () => { if (current) { setError(true); setLoading(false); } },
    );
    return () => { current = false; };
  }, [load, revision]);

  return (
    <VStack gap={3} padding={3}>
      <HStack align="center" justify="between" wrap="wrap" gap={2}>
        <Heading level={3}>Integrations</Heading>
        <Button label="Refresh inventory" size="sm" variant="secondary"
          isDisabled={loading} onClick={() => setRevision(v => v + 1)} />
      </HStack>
      <Text size="sm" color="secondary">
        Read-only inventory. Artifact presence is not live health. Offline probes are not enabled engines.
      </Text>
      {loading && <div role="status">Loading integration inventory...</div>}
      {error && <div role="alert">Integration inventory unavailable. Refresh to retry.</div>}
      {items.map(item => (
        <VStack key={item.id} gap={1} padding={2}>
          <HStack align="center" justify="between" gap={2} wrap="wrap">
            <Heading level={4}>{item.name} {item.version}</Heading>
            <Badge variant="neutral" label={stateLabels[item.state]} />
          </HStack>
          <Text size="sm">{item.scope}</Text>
          <Text size="sm" color="secondary">{item.limit}</Text>
          {Object.entries(item.installed_versions).map(([name, version]) => (
            <Text key={name} size="sm" color="secondary">{name}: {version ?? 'not installed'}</Text>
          ))}
        </VStack>
      ))}
    </VStack>
  );
}
