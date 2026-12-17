import { useState } from 'react';
import { AlertDialog } from '@astryxdesign/core/AlertDialog';
import { Button } from '@astryxdesign/core/Button';
import { HStack, VStack } from '@astryxdesign/core/Layout';
import { Heading, Text } from '@astryxdesign/core/Text';
import { TextArea } from '@astryxdesign/core/TextArea';
import { TextInput } from '@astryxdesign/core/TextInput';
import { Token } from '@astryxdesign/core/Token';

export type MemoryTool =
  | 'magnitude_search_project_memory'
  | 'magnitude_save_project_memory'
  | 'magnitude_delete_project_memory';

export type MemoryEntry = {
  id: string;
  title: string;
  content: string;
  source: string;
  source_conversation_id?: string | null;
};

const emptyEntry: MemoryEntry = { id: '', title: '', content: '', source: '' };

export function buildSaveMemoryArgs(
  workspace: string,
  draft: MemoryEntry,
  selectedConversationId?: string | null,
): Record<string, unknown> {
  const sourceConversationId = (draft.source_conversation_id || selectedConversationId || '').trim();
  return {
    workspace: workspace.trim(),
    title: draft.title,
    content: draft.content,
    source: draft.source,
    ...(draft.id ? { memory_id: draft.id } : {}),
    ...(sourceConversationId ? { source_conversation_id: sourceConversationId } : {}),
  };
}

export function ProjectMemoryPanel({ initialWorkspace, selectedConversationId, call }: {
  initialWorkspace: string;
  selectedConversationId?: string | null;
  call: (tool: MemoryTool, args: Record<string, unknown>) => Promise<Record<string, unknown>>;
}) {
  const [workspace, setWorkspace] = useState(initialWorkspace);
  const [query, setQuery] = useState('');
  const [rows, setRows] = useState<MemoryEntry[] | null>(null);
  const [entry, setEntry] = useState<MemoryEntry | null>(null);
  const [deleting, setDeleting] = useState<MemoryEntry | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function search() {
    const result = await call('magnitude_search_project_memory', { workspace: workspace.trim(), query });
    if (!Array.isArray(result.memories)) throw new Error('The server did not return a memory list.');
    setRows(result.memories);
  }

  async function perform(action: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  async function save(draft: MemoryEntry) {
    await call('magnitude_save_project_memory', buildSaveMemoryArgs(workspace, draft, selectedConversationId));
    setEntry(null);
    setRows(null);
    await search();
  }

  async function remove(target: MemoryEntry) {
    await call('magnitude_delete_project_memory', { workspace: workspace.trim(), memory_id: target.id });
    setDeleting(null);
    if (entry?.id === target.id) setEntry(null);
    setRows(null);
    await search();
  }

  return (
    <VStack padding={3} gap={3}>
      <Heading level={4}>Project memory</Heading>
      <TextInput label="Workspace path" value={workspace} isDisabled={busy} onChange={value => {
        setWorkspace(value);
        setRows(null);
        setEntry(null);
        setError(null);
      }} />
      <TextInput label="Search memory" value={query} onChange={setQuery} isDisabled={busy}
        onEnter={() => { if (workspace.trim()) void perform(search); }} />
      <HStack gap={2} wrap="wrap">
        <Button label="Search" isDisabled={busy || !workspace.trim()} onClick={() => void perform(search)} />
        <Button label="New memory" variant="secondary" isDisabled={busy || !workspace.trim()} onClick={() => setEntry({ ...emptyEntry })} />
      </HStack>
      {error && <Text>{error}</Text>}
      {entry && (
        <VStack gap={2}>
          <Heading level={5}>{entry.id ? 'Edit memory' : 'New memory'}</Heading>
          <TextInput label="Title" value={entry.title} isDisabled={busy} onChange={title => setEntry({ ...entry, title })} />
          <TextArea label="Content" value={entry.content} isDisabled={busy} onChange={content => setEntry({ ...entry, content })} />
          <TextInput label="Source" value={entry.source} isDisabled={busy} onChange={source => setEntry({ ...entry, source })} />
          <HStack gap={2} wrap="wrap">
            <Button label="Cancel" variant="secondary" isDisabled={busy} onClick={() => setEntry(null)} />
            <Button label="Save memory" isDisabled={busy || !entry.title.trim() || !entry.content.trim() || !entry.source.trim()}
              onClick={() => void perform(() => save(entry))} />
          </HStack>
        </VStack>
      )}
      {rows?.length === 0 && <Text>No matching memories.</Text>}
      {rows?.map(row => (
        <VStack key={row.id} gap={1}>
          <Heading level={5}>{row.title}</Heading>
          <Text>{row.content}</Text>
          <HStack gap={2} align="center" wrap="wrap">
            <Text size="sm" color="secondary">{row.source}</Text>
            {row.source_conversation_id && (
              <Token label={`Chat: ${row.source_conversation_id}`} size="sm" description="Source conversation ID" />
            )}
          </HStack>
          <HStack gap={2} wrap="wrap">
            <Button label="Edit" size="sm" variant="secondary" isDisabled={busy} onClick={() => setEntry(row)} />
            <Button label="Delete" size="sm" variant="destructive" isDisabled={busy} onClick={() => setDeleting(row)} />
          </HStack>
        </VStack>
      ))}
      <AlertDialog isOpen={deleting !== null} onOpenChange={open => { if (!open && !busy) setDeleting(null); }}
        title="Delete memory?" description={deleting?.title ?? ''} actionLabel="Delete memory" cancelLabel="Cancel"
        actionVariant="destructive" isActionLoading={busy}
        onAction={() => { if (deleting) void perform(() => remove(deleting)); }} />
    </VStack>
  );
}
