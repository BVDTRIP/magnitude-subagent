import { useState } from 'react';
import { AlertDialog } from '@astryxdesign/core/AlertDialog';
import { Dialog } from '@astryxdesign/core/Dialog';
import { Badge } from '@astryxdesign/core/Badge';
import { Button } from '@astryxdesign/core/Button';
import { CheckboxList, CheckboxListItem } from '@astryxdesign/core/CheckboxList';
import { DropdownMenu } from '@astryxdesign/core/DropdownMenu';
import { Icon } from '@astryxdesign/core/Icon';
import { HStack, LayoutHeader, VStack } from '@astryxdesign/core/Layout';
import { StatusDot } from '@astryxdesign/core/StatusDot';
import { Heading, Text } from '@astryxdesign/core/Text';
import { Token } from '@astryxdesign/core/Token';

import {
  ArrowPathIcon,
  CpuChipIcon,
  FolderIcon,
  PlusIcon,
  TrashIcon,
} from '@heroicons/react/24/outline';

import { chatDelegationChoices, shortModel, updateConversationExportSelection, type ChatDelegation, type ChatPanel, type ConversationExportResult, type InstalledModel, type SessionSummary } from '../chatState';
import { PersonaEditor, type ChatPersona } from './PersonaEditor';
import { modelLoadAllowed, modelStatusLabel } from '../modelCatalog';

export interface ChatHeaderProps {
  magnitudeStatus: 'loading' | 'ok' | 'error';
  activeModel: string;
  installedModels: InstalledModel[];
  switchingModel: boolean;
  isBusy: boolean;
  sessions: SessionSummary[];
  selectedConversationId: string | null;
  metaMode: string;
  metaWorkspace: string;
  newChatDelegation: ChatDelegation;
  onChangeNewChatDelegation: (choice: ChatDelegation) => void;
  sessionDelegation: string;
  personas: ChatPersona[];
  onMutatePersona: React.ComponentProps<typeof PersonaEditor>['mutate'];
  personaError: string | null;
  newChatPersonaId: string | null;
  onChangeNewChatPersona: (id: string | null) => void;
  onSelectModel: (modelId: string) => void | Promise<void>;
  onSelectSession: (conversationId: string) => void | Promise<void>;
  onNewChat: () => void;
  onDeleteSession: () => void | Promise<void>;
  onImportSession: () => void;
  onExportSession: (format: 'json' | 'markdown') => void | Promise<void>;
  onExportConversations: (conversationIds: string[]) => Promise<ConversationExportResult>;
  exportingSession: boolean;
  onRefreshSessions: () => void | Promise<void>;
  activePanel: ChatPanel;
  onSelectPanel: (panel: ChatPanel) => void;
}

/**
 * Pure-Astryx header for Magnitude Chat.
 *
 * Responsive contract (narrow aux_pane ~360px and wide panes):
 * - Row 1: title + status/model control (`HStack wrap="wrap"` prevents clipping).
 * - Row 2: session selector + numeric session count + icon actions (`HStack wrap="wrap"`).
 * - Row 3: optional session mode Token and workspace path (`HStack wrap="wrap"`).
 */
export function ChatHeader({
  magnitudeStatus,
  activeModel,
  installedModels,
  switchingModel,
  isBusy,
  sessions,
  selectedConversationId,
  metaMode,
  metaWorkspace,
  newChatDelegation,
  onChangeNewChatDelegation,
  sessionDelegation,
  personas,
  personaError,
  onMutatePersona,
  newChatPersonaId,
  onChangeNewChatPersona,
  onSelectModel,
  onSelectSession,
  onNewChat,
  onDeleteSession,
  onImportSession,
  onExportSession,
  onExportConversations,
  exportingSession,
  onRefreshSessions,
  activePanel,
  onSelectPanel,
}: ChatHeaderProps) {
  const [isDeleteDialogOpen, setIsDeleteDialogOpen] = useState(false);
  const [isDeleting, setIsDeleting] = useState(false);
  const [isBundleExportOpen, setIsBundleExportOpen] = useState(false);
  const [bundleSelection, setBundleSelection] = useState<string[]>([]);
  const [editingPersona, setEditingPersona] = useState<ChatPersona | null | undefined>();
  const selectedPersona = personas.find(persona => persona.id === newChatPersonaId);

  const statusDotVariant =
    magnitudeStatus === 'ok' ? 'success' : magnitudeStatus === 'error' ? 'error' : 'neutral';
  const statusDotLabel =
    magnitudeStatus === 'ok'
      ? 'Magnitude online'
      : magnitudeStatus === 'error'
        ? 'Magnitude error'
        : 'Magnitude loading';

  const currentSession = sessions.find((s) => s.conversation_id === selectedConversationId);
  const sessionMenuLabel = currentSession
    ? `${currentSession.mode || 'chat'} · ${currentSession.turn_count ?? 0}t · ${(currentSession.last_prompt || currentSession.conversation_id).slice(0, 22)}`
    : sessions.length > 0
      ? 'Select session'
      : 'No sessions';

  const sessionMenuItems = sessions.map((s) => ({
    label: `${s.mode || 'chat'} · ${s.turn_count ?? 0}t · ${(s.last_prompt || s.conversation_id).slice(0, 42)}`,
    onClick: () => {
      void onSelectSession(s.conversation_id);
    },
  }));

  const modelMenuItems = installedModels
    .filter(modelLoadAllowed)
    .map((m) => ({
      label: `${m.name || shortModel(m.id)} (${modelStatusLabel(m)})`,
      onClick: () => {
        void onSelectModel(m.id);
      },
    }));

  const deleteTargetLabel = currentSession
    ? (currentSession.last_prompt || currentSession.conversation_id).slice(0, 60)
    : selectedConversationId || 'this session';

  const handleConfirmDelete = async () => {
    if (isDeleting) return;
    setIsDeleting(true);
    try {
      await onDeleteSession();
    } finally {
      setIsDeleting(false);
      setIsDeleteDialogOpen(false);
    }
  };

  return (
    <LayoutHeader padding={3}>
      <VStack gap={2}>
        <HStack gap={2} align="center" justify="between" wrap="wrap">
          <HStack gap={2} align="center">
            <Icon icon={CpuChipIcon} size="sm" />
            <Heading level={4}>Magnitude Chat</Heading>
          </HStack>

          <HStack gap={1} align="center" wrap="wrap">
            <Button label={activePanel === "models" ? "Back to chat" : "Models"} size="sm" variant="ghost" onClick={() => onSelectPanel(activePanel === "models" ? "chat" : "models")} />
            <Button label={activePanel === "integrations" ? "Back to chat" : "Integrations"} size="sm" variant="ghost" onClick={() => onSelectPanel(activePanel === "integrations" ? "chat" : "integrations")} />
            <Button label={activePanel === 'memory' ? 'Back to chat' : 'Project memory'} size="sm" variant="ghost" onClick={() => onSelectPanel(activePanel === 'memory' ? 'chat' : 'memory')} />
            <Button label={activePanel === 'workspace' ? 'Back to chat' : 'Workspace'} size="sm" variant="ghost" onClick={() => onSelectPanel(activePanel === 'workspace' ? 'chat' : 'workspace')} />
            <StatusDot variant={statusDotVariant} label={statusDotLabel} isPulsing={isBusy} />
            {magnitudeStatus === 'ok' && modelMenuItems.length > 0 && !isBusy ? (
              <DropdownMenu
                button={{
                  label: switchingModel ? 'Loading...' : shortModel(activeModel),
                  tooltip: 'Switch local model',
                  variant: 'ghost',
                  size: 'sm',
                }}
                items={modelMenuItems}
                menuMaxHeight={260}
              />
            ) : (
              <Text size="sm" color="secondary">
                {switchingModel ? 'Loading...' : shortModel(activeModel)}
              </Text>
            )}
          </HStack>
        </HStack>

        <HStack gap={1} align="center" justify="between" wrap="wrap">
          <HStack gap={1} align="center" wrap="wrap">
            {sessionMenuItems.length > 0 ? (
              <DropdownMenu
                button={{
                  label: sessionMenuLabel,
                  tooltip: 'Switch session',
                  variant: 'secondary',
                  size: 'sm',
                }}
                items={sessionMenuItems}
                menuMaxHeight={280}
              />
            ) : (
              <Text size="sm" color="secondary">
                No sessions
              </Text>
            )}
            {sessions.length > 0 && <Badge variant="neutral" label={String(sessions.length)} />}
          </HStack>

          <HStack gap={1} align="center">
            <Button
              label="New chat"
              tooltip="New chat"
              variant="ghost"
              size="sm"
              icon={<Icon icon={PlusIcon} size="sm" />}
              isIconOnly
              isDisabled={isBusy}
              onClick={onNewChat}
            />
            <Button label="Import" variant="ghost" size="sm" isDisabled={isBusy} onClick={onImportSession} />
            {sessions.length > 0 && (
              <Button
                label="Export multiple"
                size="sm"
                variant="ghost"
                isDisabled={isBusy || exportingSession}
                onClick={() => {
                  setBundleSelection([]);
                  setIsBundleExportOpen(true);
                }}
              />
            )}
            {selectedConversationId && (
              <DropdownMenu
                button={{ label: 'Export', size: 'sm', variant: 'ghost', isDisabled: isBusy || exportingSession }}
                items={[
                  { label: 'JSON', onClick: () => void onExportSession('json') },
                  { label: 'Markdown', onClick: () => void onExportSession('markdown') },
                ]}
              />
            )}
            {selectedConversationId && (
              <Button
                label="Delete session"
                tooltip="Delete session"
                variant="ghost"
                size="sm"
                icon={<Icon icon={TrashIcon} size="sm" />}
                isIconOnly
                isDisabled={isBusy || isDeleting}
                onClick={() => setIsDeleteDialogOpen(true)}
              />
            )}
            <Button
              label="Refresh sessions"
              tooltip="Refresh sessions"
              variant="ghost"
              size="sm"
              icon={<Icon icon={ArrowPathIcon} size="sm" />}
              isIconOnly
              onClick={() => void onRefreshSessions()}
            />
          </HStack>
        </HStack>

        <HStack gap={2} align="center" wrap="wrap">
          {selectedConversationId ? (
            <Text size="sm" color="secondary">{sessionDelegation}</Text>
          ) : (
            <DropdownMenu
              button={{
                label: 'Sub-agents: ' + chatDelegationChoices.find(choice => choice.value === newChatDelegation)?.label,
                tooltip: 'Select roles for the new chat',
                size: 'sm',
                variant: 'secondary',
                isDisabled: isBusy,
              }}
              items={chatDelegationChoices.map(choice => ({
                label: choice.label,
                onClick: () => onChangeNewChatDelegation(choice.value),
              }))}
            />
          )}
          {!selectedConversationId && personas.length > 0 && (
            <DropdownMenu
              button={{
                label: 'Persona: ' + (selectedPersona?.name ?? 'Default'),
                tooltip: 'Select a persona for the new chat',
                size: 'sm',
                variant: 'secondary',
                isDisabled: isBusy,
              }}
              items={[
                { label: 'Default', onClick: () => onChangeNewChatPersona(null) },
                ...personas.map(persona => ({
                  label: persona.name,
                  onClick: () => onChangeNewChatPersona(persona.id),
                })),
              ]}
            />
          )}
          {!selectedConversationId && personas.length > 0 && !personaError && (
            <>
              <Button label="New persona" size="sm" variant="ghost" isDisabled={isBusy} onClick={() => setEditingPersona(null)} />
              {selectedPersona?.id.startsWith('custom-') && (
                <Button label="Edit persona" size="sm" variant="ghost" isDisabled={isBusy} onClick={() => setEditingPersona(selectedPersona)} />
              )}
            </>
          )}
        </HStack>

        {!selectedConversationId && personaError && (
          <Text size="sm" color="secondary">{personaError}</Text>
        )}

        {(metaMode || metaWorkspace) && (
          <HStack gap={2} align="center" wrap="wrap">
            {metaMode && <Token label={metaMode} size="sm" color="blue" />}
            {metaWorkspace && (
              <HStack gap={1} align="center">
                <Icon icon={FolderIcon} size="sm" />
                <Text size="sm" color="secondary">
                  {metaWorkspace}
                </Text>
              </HStack>
            )}
          </HStack>
        )}
      </VStack>

      {editingPersona !== undefined && (
        <PersonaEditor persona={editingPersona} onClose={() => setEditingPersona(undefined)} mutate={onMutatePersona} />
      )}

      {isBundleExportOpen && (
        <Dialog isOpen purpose="form" onOpenChange={open => { if (!open && !exportingSession) setIsBundleExportOpen(false); }}>
          <VStack gap={2}>
            <Heading level={4}>Export conversations</Heading>
            <Text size="sm" color="secondary">Select up to 100 saved conversations with messages.</Text>
            <HStack gap={2}>
              <Button label="Select all" size="sm" variant="secondary" isDisabled={exportingSession}
                onClick={() => setBundleSelection(sessions.filter(s => (s.turn_count ?? 0) > 0).slice(0, 100).map(s => s.conversation_id))} />
              <Button label="Clear" size="sm" variant="ghost" isDisabled={exportingSession} onClick={() => setBundleSelection([])} />
            </HStack>
            <CheckboxList label="Conversations" description={`${bundleSelection.length} of 100 selected`} value={bundleSelection}
              isDisabled={exportingSession} onChange={ids => setBundleSelection(updateConversationExportSelection(bundleSelection, ids))} density="compact" hasDividers>
              {sessions.filter(s => (s.turn_count ?? 0) > 0).map(s => (
                <CheckboxListItem key={s.conversation_id} value={s.conversation_id}
                  label={`${s.mode || 'chat'} · ${s.turn_count ?? 0} turns · ${(s.last_prompt || s.conversation_id).slice(0, 42)}`} />
              ))}
            </CheckboxList>
            <HStack gap={2} justify="end">
              <Button label="Cancel" variant="secondary" isDisabled={exportingSession} onClick={() => setIsBundleExportOpen(false)} />
              <Button label="Export JSON" isLoading={exportingSession} isDisabled={bundleSelection.length === 0 || exportingSession}
                onClick={async () => {
                  const result = await onExportConversations(bundleSelection);
                  if (result === 'success') setIsBundleExportOpen(false);
                }} />
            </HStack>
          </VStack>
        </Dialog>
      )}
      <AlertDialog
        isOpen={isDeleteDialogOpen && Boolean(selectedConversationId)}
        onOpenChange={(open) => {
          if (!isDeleting) {
            setIsDeleteDialogOpen(open);
          }
        }}
        title="Delete session?"
        description={`This will permanently remove "${deleteTargetLabel}" and its local transcript. This action cannot be undone.`}
        actionLabel="Delete session"
        cancelLabel="Cancel"
        actionVariant="destructive"
        isActionLoading={isDeleting}
        onAction={() => void handleConfirmDelete()}
      />
    </LayoutHeader>
  );
}
