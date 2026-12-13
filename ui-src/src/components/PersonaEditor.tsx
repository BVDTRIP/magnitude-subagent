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
  temperature?: number | null;
  top_p?: number | null;
}

export interface SamplingCheck {
  ok: boolean;
  value: number | null;
  error?: string;
}

export function parseSamplingHint(
  raw: string,
  opts: { label: string; low: number; high: number; allowLow: boolean },
): SamplingCheck {
  const trimmed = raw.trim();
  if (!trimmed) return { ok: true, value: null };
  const num = Number(trimmed);
  if (!Number.isFinite(num)) {
    return { ok: false, value: null, error: `${opts.label} must be a finite number.` };
  }
  const below = opts.allowLow ? num < opts.low : num <= opts.low;
  if (below || num > opts.high) {
    const bound = opts.allowLow ? `${opts.low} to ${opts.high}` : `> ${opts.low} and <= ${opts.high}`;
    return { ok: false, value: null, error: `${opts.label} must be ${bound}.` };
  }
  return { ok: true, value: num };
}

type PersonaMutation = (
  tool: 'magnitude_save_persona' | 'magnitude_delete_persona',
  args: Record<string, unknown>,
) => Promise<void>;

export function PersonaEditor({ persona, onClose, mutate }: {
  persona: ChatPersona | null;
  onClose: () => void;
  mutate: PersonaMutation;
}) {
  const [name, setName] = useState(persona?.name ?? '');
  const [instructions, setInstructions] = useState(persona?.instructions ?? '');
  const [model, setModel] = useState(persona?.model ?? '');
  const [temperature, setTemperature] = useState(persona?.temperature != null ? String(persona.temperature) : '');
  const [topP, setTopP] = useState(persona?.top_p != null ? String(persona.top_p) : '');
  const [pending, setPending] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const tempCheck = parseSamplingHint(temperature, { label: 'Temperature', low: 0, high: 2, allowLow: true });
  const topPCheck = parseSamplingHint(topP, { label: 'Top-p', low: 0, high: 1, allowLow: false });

  async function submit() {
    if (pending) return;
    if (!confirmDelete && (!tempCheck.ok || !topPCheck.ok)) {
      setError(tempCheck.error ?? topPCheck.error ?? 'Invalid sampling parameter.');
      return;
    }
    setPending(true);
    setError(null);
    try {
      if (confirmDelete && persona) {
        await mutate('magnitude_delete_persona', { persona_id: persona.id });
      } else {
        await mutate('magnitude_save_persona', {
          name,
          instructions,
          model,
          temperature: tempCheck.value,
          top_p: topPCheck.value,
          ...(persona ? { persona_id: persona.id } : {}),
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
            <HStack gap={2} wrap="wrap">
              <TextInput
                label="Temperature (0–2)"
                value={temperature}
                onChange={setTemperature}
                inputMode="decimal"
                placeholder="e.g. 0.7"
                isOptional
                isDisabled={pending}
                status={tempCheck.error ? { type: 'error', message: tempCheck.error } : undefined}
              />
              <TextInput
                label="Top-p (0–1)"
                value={topP}
                onChange={setTopP}
                inputMode="decimal"
                placeholder="e.g. 0.9"
                isOptional
                isDisabled={pending}
                status={topPCheck.error ? { type: 'error', message: topPCheck.error } : undefined}
              />
            </HStack>
            <Text size="sm" color="secondary">
              Sampling hints are stored and forwarded on direct HTTP calls (not yet supported by LocalHarness SDK runs).
            </Text>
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
            isDisabled={pending || (!confirmDelete && (!name.trim() || !instructions.trim() || !tempCheck.ok || !topPCheck.ok))}
            onClick={() => void submit()}
          />
        </HStack>
      </VStack>
    </Dialog>
  );
}
