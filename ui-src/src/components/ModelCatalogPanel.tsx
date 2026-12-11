import { useState } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { DropdownMenu } from '@astryxdesign/core/DropdownMenu';
import { HStack, VStack } from '@astryxdesign/core/Layout';
import { Heading, Text } from '@astryxdesign/core/Text';
import type { InstalledModel } from '../chatState';
import { modelDetailRows, modelLoadAllowed, modelStatusLabel } from '../modelCatalog';

interface Props {
  models: InstalledModel[];
  status: 'loading' | 'ok' | 'error';
  activeModel: string;
  busy: boolean;
  onRefresh: () => Promise<void>;
  onLoad: (id: string) => Promise<void>;
}

export function ModelCatalogPanel({ models, status, activeModel, busy, onRefresh, onLoad }: Props) {
  const [selectedId, setSelectedId] = useState('');
  const [refreshing, setRefreshing] = useState(false);
  const selected = models.find(model => model.id === selectedId)
    ?? models.find(model => model.id === activeModel) ?? models[0];
  const refresh = async () => {
    setRefreshing(true);
    try { await onRefresh(); } finally { setRefreshing(false); }
  };

  return (
    <VStack padding={3} gap={3}>
      <HStack align="center" justify="between" wrap="wrap" gap={2}>
        <Heading level={3}>Models</Heading>
        <Button label="Refresh catalog" size="sm" isLoading={refreshing} onClick={() => void refresh()} />
      </HStack>
      {status === 'loading' || refreshing ? (
        <Text size="sm" color="secondary">Reading model catalog…</Text>
      ) : status === 'error' ? (
        <Text size="sm">Model catalog unavailable. Refresh to retry.</Text>
      ) : !selected ? (
        <Text size="sm" color="secondary">No models reported by Magnitude.</Text>
      ) : (
        <VStack gap={3}>
          <Text size="sm" color="secondary">{models.length} models · capabilities declared by Magnitude, not benchmark results.</Text>
          <DropdownMenu
            button={{ label: selected.name || selected.id, size: 'sm', variant: 'secondary' }}
            items={models.map(model => ({
              label: (model.name || model.id) + ' · ' + modelStatusLabel(model),
              onClick: () => setSelectedId(model.id),
            }))}
            menuMaxHeight={280}
          />
          <HStack align="center" justify="between" wrap="wrap" gap={2}>
            <Text size="sm">{modelStatusLabel(selected)}</Text>
            {modelLoadAllowed(selected) && selected.status !== 'Ready' && (
              <Button label="Load model" size="sm" isDisabled={busy} onClick={() => void onLoad(selected.id)} />
            )}
          </HStack>
          <Text size="sm" color="secondary">{selected.id}</Text>
          <VStack gap={2}>
            {modelDetailRows(selected).map(row => (
              <VStack key={row.label} gap={1}>
                <Text size="sm" color="secondary">{row.label}</Text>
                <Text size="sm">{row.value}</Text>
              </VStack>
            ))}
          </VStack>
        </VStack>
      )}
    </VStack>
  );
}
