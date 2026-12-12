import { useState } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { Dialog } from '@astryxdesign/core/Dialog';
import { FileInput } from '@astryxdesign/core/FileInput';
import { HStack, VStack } from '@astryxdesign/core/Layout';
import { Heading } from '@astryxdesign/core/Text';

export function TranscriptImportDialog({ onImport, onClose }: {
  onImport: (content: string) => Promise<void>;
  onClose: () => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (!file || busy) return;
    setBusy(true);
    setError(null);
    try {
      await onImport(await file.text());
      onClose();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog isOpen purpose="form" onOpenChange={open => { if (!open && !busy) onClose(); }}>
      <VStack gap={3}>
        <Heading level={4}>Import conversation</Heading>
        <FileInput label="Conversation JSON export" description="Magnitude or Locally Uncensored" accept=".json,application/json" maxSize={8_000_000}
          value={file} isDisabled={busy}
          status={error ? { type: 'error', message: error } : undefined}
          onChange={value => {
            setFile(Array.isArray(value) ? value[0] ?? null : value);
            setError(null);
          }} />
        <HStack gap={2} wrap="wrap">
          <Button label="Cancel" variant="secondary" isDisabled={busy} onClick={onClose} />
          <Button label="Import" isDisabled={busy || !file} onClick={() => void submit()} />
        </HStack>
      </VStack>
    </Dialog>
  );
}
