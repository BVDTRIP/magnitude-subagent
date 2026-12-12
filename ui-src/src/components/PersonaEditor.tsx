import { useState } from 'react';
import { Button } from '@astryxdesign/core/Button';
import { Dialog } from '@astryxdesign/core/Dialog';
import { HStack, VStack } from '@astryxdesign/core/Layout';
import { Heading, Text } from '@astryxdesign/core/Text';
import { TextArea } from '@astryxdesign/core/TextArea';
import { TextInput } from '@astryxdesign/core/TextInput';

export interface ChatPersona {
  id: string;
  name: string;
  instructions: string;
  model?: string | null;
}

type PersonaMutation = (
  tool: 'magnitude_save_persona' | 'magnitude_delete_persona',
  args: Record<string, string>,
) => Promise<void>;

export function PersonaEditor({ persona, onClose, mutate }: {
  persona: ChatPersona | null;
  onClose: () => void;
  mutate: PersonaMutation;
}) {
  const [name, setName] = useState(persona?.name ?? '');
  const [instructions, setInstructions] = useState(persona?.instructions ?? '');
  const [model, setModel] = useState(persona?.model ?? '');
  const [pending, setPending] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    if (pending) return;
    setPending(true);
    setError(null);
    try {
      if (confirmDelete && persona) {
        await mutate('magnitude_delete_persona', { persona_id: persona.id });
      } else {
        await mutate('magnitude_save_persona', {
          name, instructions, model, ...(persona ? { persona_id: persona.id } : {}),
        });
      }
      onClose();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setPending(false);
    }
  }

  return (
    <Dialog isOpen purpose="form" onOpenChange={open => { if (!open && !pending) onClose(); }}>
      <VStack gap={3}>
        <Heading level={4}>{confirmDelete ? 'Delete persona?' : persona ? 'Edit persona' : 'New persona'}</Heading>
        {confirmDelete ? (
          <Text>Delete {persona?.name}? Existing conversations keep their instructions.</Text>
        ) : (
          <>
            <TextInput label="Name" value={name} onChange={setName} isRequired isDisabled={pending} />
            <TextArea label="Instructions" value={instructions} onChange={setInstructions} rows={5} isRequired isDisabled={pending} />
            <TextInput label="Preferred model ID" value={model} onChange={setModel} isOptional isDisabled={pending} />
          </>
        )}
        {error && <Text>{error}</Text>}
        <HStack gap={2} wrap="wrap">
          <Button label="Cancel" variant="secondary" isDisabled={pending} onClick={confirmDelete ? () => { setConfirmDelete(false); setError(null); } : onClose} />
          {persona && !confirmDelete && (
            <Button label="Delete" variant="destructive" isDisabled={pending} onClick={() => { setConfirmDelete(true); setError(null); }} />
          )}
          <Button
            label={confirmDelete ? 'Delete persona' : 'Save persona'}
            variant={confirmDelete ? 'destructive' : 'primary'}
            isDisabled={pending || (!confirmDelete && (!name.trim() || !instructions.trim()))}
            onClick={() => void submit()}
          />
        </HStack>
      </VStack>
    </Dialog>
  );
}
