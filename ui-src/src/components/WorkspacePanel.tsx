import { useCallback, useEffect, useState } from 'react';
import { AlertDialog } from '@astryxdesign/core/AlertDialog';
import { Badge } from '@astryxdesign/core/Badge';
import { Banner } from '@astryxdesign/core/Banner';
import { Button } from '@astryxdesign/core/Button';
import { Code } from '@astryxdesign/core/Code';
import { CodeBlock } from '@astryxdesign/core/CodeBlock';
import { Divider } from '@astryxdesign/core/Divider';
import { HStack, VStack } from '@astryxdesign/core/Layout';
import { Selector } from '@astryxdesign/core/Selector';
import { Tab, TabList } from '@astryxdesign/core/TabList';
import { Heading, Text } from '@astryxdesign/core/Text';
import { TextArea } from '@astryxdesign/core/TextArea';
import { TextInput } from '@astryxdesign/core/TextInput';
import { Token } from '@astryxdesign/core/Token';
import type { ChatPersona } from './PersonaEditor';

export type WorkflowEngine = 'agent' | 'deepagents' | 'mcp_agent';
export type WorkflowMode = 'coding' | 'readonly' | 'chat';

export interface StagedChangeItem {
  id: string;
  workspace: string;
  rel_path: string;
  base_sha256: string;
  diff: string;
  status: string;
  created_at: number;
  applied_at: number | null;
}

export interface WorkflowPresetItem {
  id: string;
  name: string;
  engine: WorkflowEngine;
  mode: WorkflowMode;
  persona_id: string | null;
  prompt_template: string;
  max_model_calls: number;
}

export interface ApprovalRequestItem {
  id: string;
  conversation_id: string | null;
  tool_name: string;
  args_summary: string;
  status: string;
  reason: string | null;
  created_at: number;
  expires_at: number;
  decided_at: number | null;
}

export type ApprovalDecision = 'approve' | 'deny';

export function buildDecideApprovalArgs(
  requestId: string,
  decision: ApprovalDecision,
  reason: string,
): { request_id: string; decision: ApprovalDecision; reason?: string } {
  const trimmed = reason.trim();
  return {
    request_id: requestId,
    decision,
    ...(trimmed ? { reason: trimmed } : {}),
  };
}

export interface PresetDraft {
  name: string;
  engine: WorkflowEngine;
  mode: WorkflowMode;
  personaId: string | null;
  promptTemplate: string;
  maxModelCalls: string;
}

export type PresetDraftValidation =
  | {
      ok: true;
      args: {
        name: string;
        engine: WorkflowEngine;
        mode: WorkflowMode;
        prompt_template: string;
        persona_id: string | null;
        max_model_calls: number;
      };
    }
  | { ok: false; error: string };

const VALID_ENGINES: WorkflowEngine[] = ['agent', 'deepagents', 'mcp_agent'];
const VALID_MODES: WorkflowMode[] = ['coding', 'readonly', 'chat'];

export function validateWorkflowPresetDraft(draft: PresetDraft): PresetDraftValidation {
  const name = draft.name.trim();
  const promptTemplate = draft.promptTemplate.trim();
  if (!name || name.length > 100) {
    return { ok: false, error: 'Name must be 1–100 characters.' };
  }
  if (!promptTemplate || promptTemplate.length > 16000) {
    return { ok: false, error: 'Prompt template must be 1–16000 characters.' };
  }
  if (!VALID_ENGINES.includes(draft.engine)) {
    return { ok: false, error: 'Select a valid workflow engine.' };
  }
  if (!VALID_MODES.includes(draft.mode)) {
    return { ok: false, error: 'Select a valid workflow mode.' };
  }
  const calls = Number(draft.maxModelCalls.trim());
  if (!Number.isInteger(calls) || calls < 1 || calls > 100) {
    return { ok: false, error: 'Max model calls must be an integer between 1 and 100.' };
  }
  return {
    ok: true,
    args: {
      name,
      engine: draft.engine,
      mode: draft.mode,
      prompt_template: promptTemplate,
      persona_id: draft.personaId?.trim() || null,
      max_model_calls: calls,
    },
  };
}

interface WorkspacePanelProps {
  initialWorkspace: string;
  selectedConversationId: string | null;
  personas: ChatPersona[];
  isBusy: boolean;
  callTool: (name: string, args: Record<string, unknown>) => Promise<Record<string, any> | null>;
  onTrackAsyncRun: (prompt: string, payload: Record<string, any>) => Promise<void>;
  onRefreshSessions: () => Promise<void>;
}

const emptyDraft: PresetDraft = {
  name: '',
  engine: 'agent',
  mode: 'coding',
  personaId: null,
  promptTemplate: '{prompt}',
  maxModelCalls: '20',
};

export function WorkspacePanel({
  initialWorkspace,
  selectedConversationId,
  personas,
  isBusy,
  callTool,
  onTrackAsyncRun,
  onRefreshSessions,
}: WorkspacePanelProps) {
  const [tab, setTab] = useState<'changes' | 'workflows' | 'approvals'>('changes');

  // Staged changes state
  const [workspaceFilter, setWorkspaceFilter] = useState(initialWorkspace);
  const [changes, setChanges] = useState<StagedChangeItem[]>([]);
  const [loadingChanges, setLoadingChanges] = useState(false);
  const [actingChange, setActingChange] = useState<{ id: string; kind: 'apply' | 'discard' } | null>(null);
  const [changesError, setChangesError] = useState<string | null>(null);
  const [changesNotice, setChangesNotice] = useState<string | null>(null);

  // Workflow presets state
  const [presets, setPresets] = useState<WorkflowPresetItem[]>([]);
  const [loadingPresets, setLoadingPresets] = useState(false);
  const [showCreateForm, setShowCreateForm] = useState(false);
  const [draft, setDraft] = useState<PresetDraft>(emptyDraft);
  const [savingPreset, setSavingPreset] = useState(false);
  const [deletingPreset, setDeletingPreset] = useState<WorkflowPresetItem | null>(null);
  const [isDeletingPreset, setIsDeletingPreset] = useState(false);
  const [runPrompt, setRunPrompt] = useState('');
  const [runWorkspace, setRunWorkspace] = useState(initialWorkspace);
  const [runningPresetId, setRunningPresetId] = useState<string | null>(null);
  const [presetsError, setPresetsError] = useState<string | null>(null);
  const [presetsNotice, setPresetsNotice] = useState<string | null>(null);
  const [runOutput, setRunOutput] = useState<{ presetName: string; text: string } | null>(null);

  // Pending approvals state
  const [approvals, setApprovals] = useState<ApprovalRequestItem[]>([]);
  const [loadingApprovals, setLoadingApprovals] = useState(false);
  const [actingApproval, setActingApproval] = useState<{ id: string; decision: ApprovalDecision } | null>(null);
  const [approvalReason, setApprovalReason] = useState('');
  const [approvalsError, setApprovalsError] = useState<string | null>(null);
  const [approvalsNotice, setApprovalsNotice] = useState<string | null>(null);

  const loadChanges = useCallback(async (ws = workspaceFilter) => {
    setLoadingChanges(true);
    setChangesError(null);
    try {
      const trimmed = ws.trim();
      const res = await callTool('magnitude_list_staged_changes', trimmed ? { workspace: trimmed } : {});
      if (res?.status !== 'ok' || !Array.isArray(res.changes)) {
        throw new Error(res?.detail || res?.error || 'Failed to load staged changes.');
      }
      setChanges(res.changes as StagedChangeItem[]);
    } catch (err) {
      setChangesError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoadingChanges(false);
    }
  }, [callTool, workspaceFilter]);

  const loadPresets = useCallback(async () => {
    setLoadingPresets(true);
    setPresetsError(null);
    try {
      const res = await callTool('magnitude_list_workflow_presets', {});
      if (res?.status !== 'ok' || !Array.isArray(res.presets)) {
        throw new Error(res?.detail || res?.error || 'Failed to load workflow presets.');
      }
      setPresets(res.presets as WorkflowPresetItem[]);
    } catch (err) {
      setPresetsError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoadingPresets(false);
    }
  }, [callTool]);

  const loadApprovals = useCallback(async ({ clearError = true }: { clearError?: boolean } = {}) => {
    setLoadingApprovals(true);
    if (clearError) {
      setApprovalsError(null);
    }
    try {
      const res = await callTool('magnitude_list_pending_approvals', {});
      if (res?.status !== 'ok' || !Array.isArray(res.approvals)) {
        throw new Error(res?.detail || res?.error || 'Failed to load pending approvals.');
      }
      setApprovals(res.approvals as ApprovalRequestItem[]);
    } catch (err) {
      setApprovalsError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoadingApprovals(false);
    }
  }, [callTool]);

  useEffect(() => {
    void loadChanges(initialWorkspace);
    void loadPresets();
    void loadApprovals();
    // Load initial workspace lists on mount.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function handleStagedAction(change: StagedChangeItem, kind: 'apply' | 'discard') {
    if (actingChange) return;
    setActingChange({ id: change.id, kind });
    setChangesError(null);
    setChangesNotice(null);
    try {
      const tool = kind === 'apply' ? 'magnitude_apply_staged_change' : 'magnitude_discard_staged_change';
      const res = await callTool(tool, {
        change_id: change.id,
        ...(selectedConversationId ? { conversation_id: selectedConversationId } : {}),
      });
      if (res?.status !== 'ok') {
        throw new Error(res?.detail || res?.error || `Failed to ${kind} staged change.`);
      }
      setChangesNotice(`${kind === 'apply' ? 'Applied' : 'Discarded'} ${change.rel_path}.`);
      await loadChanges();
    } catch (err) {
      setChangesError(err instanceof Error ? err.message : String(err));
    } finally {
      setActingChange(null);
    }
  }

  async function handleSavePreset() {
    if (savingPreset) return;
    const check = validateWorkflowPresetDraft(draft);
    if (!check.ok) {
      setPresetsError(check.error);
      return;
    }
    setSavingPreset(true);
    setPresetsError(null);
    setPresetsNotice(null);
    try {
      const res = await callTool('magnitude_save_workflow_preset', check.args);
      if (res?.status !== 'ok') {
        throw new Error(res?.detail || res?.error || 'Failed to save workflow preset.');
      }
      setDraft(emptyDraft);
      setShowCreateForm(false);
      setPresetsNotice(`Saved preset "${check.args.name}".`);
      await loadPresets();
    } catch (err) {
      setPresetsError(err instanceof Error ? err.message : String(err));
    } finally {
      setSavingPreset(false);
    }
  }

  async function handleDeletePreset() {
    if (!deletingPreset || isDeletingPreset) return;
    setIsDeletingPreset(true);
    setPresetsError(null);
    setPresetsNotice(null);
    try {
      const res = await callTool('magnitude_delete_workflow_preset', { preset_id: deletingPreset.id });
      if (res?.status !== 'ok') {
        throw new Error(res?.detail || res?.error || 'Failed to delete workflow preset.');
      }
      const deletedName = deletingPreset.name;
      setDeletingPreset(null);
      setPresetsNotice(`Deleted preset "${deletedName}".`);
      await loadPresets();
    } catch (err) {
      setPresetsError(err instanceof Error ? err.message : String(err));
    } finally {
      setIsDeletingPreset(false);
    }
  }

  async function handleRunPreset(preset: WorkflowPresetItem) {
    const prompt = runPrompt.trim();
    if (!prompt || runningPresetId) return;
    setRunningPresetId(preset.id);
    setPresetsError(null);
    setPresetsNotice(null);
    setRunOutput(null);
    try {
      const ws = runWorkspace.trim();
      const res = await callTool('magnitude_run_workflow_preset', {
        preset_id: preset.id,
        prompt,
        ...(ws ? { workspace: ws } : {}),
      });
      if (!res) {
        throw new Error('Unexpected empty response from workflow preset run.');
      }
      if (res.status === 'running') {
        await onTrackAsyncRun(prompt, res);
        return;
      }
      if (res.status === 'completed') {
        setPresetsNotice(`Preset "${preset.name}" completed.`);
        if (typeof res.text === 'string' && res.text.trim()) {
          setRunOutput({ presetName: preset.name, text: res.text });
        }
        if (res.conversation_id) {
          await onRefreshSessions();
        }
        return;
      }
      throw new Error(res.detail || res.error || `Workflow preset returned status: ${String(res.status)}`);
    } catch (err) {
      setPresetsError(err instanceof Error ? err.message : String(err));
    } finally {
      setRunningPresetId(null);
    }
  }

  async function handleApprovalDecision(item: ApprovalRequestItem, decision: ApprovalDecision) {
    if (actingApproval) return;
    setActingApproval({ id: item.id, decision });
    setApprovalsError(null);
    setApprovalsNotice(null);
    try {
      const res = await callTool(
        'magnitude_decide_approval',
        buildDecideApprovalArgs(item.id, decision, approvalReason),
      );
      if (res?.status !== 'ok') {
        throw new Error(res?.detail || res?.error || `Failed to ${decision} approval request.`);
      }
      setApprovalReason('');
      setApprovalsNotice(`${decision === 'approve' ? 'Approved' : 'Denied'} ${item.tool_name}.`);
      await loadApprovals();
    } catch (err) {
      setApprovalsError(err instanceof Error ? err.message : String(err));
      await loadApprovals({ clearError: false });
    } finally {
      setActingApproval(null);
    }
  }

  const presetDraftCheck = validateWorkflowPresetDraft(draft);

  return (
    <VStack padding={3} gap={3}>
      <TabList value={tab} onChange={v => setTab(v as 'changes' | 'workflows' | 'approvals')} size="sm" hasDivider>
        <Tab
          value="changes"
          label="Staged changes"
          endContent={changes.length > 0 ? <Badge variant="neutral" label={String(changes.length)} /> : undefined}
        />
        <Tab
          value="workflows"
          label="Workflow presets"
          endContent={presets.length > 0 ? <Badge variant="neutral" label={String(presets.length)} /> : undefined}
        />
        <Tab
          value="approvals"
          label="Approvals"
          endContent={approvals.length > 0 ? <Badge variant="neutral" label={String(approvals.length)} /> : undefined}
        />
      </TabList>

      {tab === 'changes' ? (
        <VStack gap={3}>
          <HStack align="center" justify="between" wrap="wrap" gap={2}>
            <Heading level={4}>Staged changes</Heading>
            <Button
              label="Refresh"
              size="sm"
              variant="secondary"
              isLoading={loadingChanges}
              isDisabled={Boolean(actingChange)}
              onClick={() => void loadChanges()}
            />
          </HStack>

          <TextInput
            label="Workspace filter"
            size="sm"
            isOptional
            placeholder="All workspaces"
            value={workspaceFilter}
            isDisabled={loadingChanges || Boolean(actingChange)}
            onChange={setWorkspaceFilter}
            onEnter={() => void loadChanges()}
          />

          {changesError && (
            <Banner
              status="error"
              title="Staged changes"
              description={changesError}
              isDismissable
              dismissLabel="Dismiss"
              onDismiss={() => setChangesError(null)}
            />
          )}

          {changesNotice && (
            <Banner
              status="success"
              title="Staged changes"
              description={changesNotice}
              isDismissable
              dismissLabel="Dismiss"
              onDismiss={() => setChangesNotice(null)}
            />
          )}

          {loadingChanges && changes.length === 0 ? (
            <Text size="sm" color="secondary">Loading staged changes…</Text>
          ) : changes.length === 0 ? (
            <Text size="sm" color="secondary">No pending staged changes.</Text>
          ) : (
            <VStack gap={3}>
              {changes.map((change, idx) => {
                const isThisActing = actingChange?.id === change.id;
                return (
                  <VStack key={change.id} gap={2}>
                    {idx > 0 && <Divider />}
                    <HStack align="center" justify="between" wrap="wrap" gap={2}>
                      <Code>{change.rel_path}</Code>
                      <Token label={change.status} size="sm" />
                    </HStack>
                    <Text size="sm" color="secondary">{change.workspace}</Text>
                    <CodeBlock
                      code={change.diff || '(no diff content)'}
                      language="diff"
                      isDiff
                      title={change.rel_path}
                      hasLanguageLabel={false}
                      isWrapped
                      maxHeight={260}
                      width="100%"
                      size="sm"
                      container="section"
                    />
                    <HStack gap={2} wrap="wrap">
                      <Button
                        label="Apply"
                        size="sm"
                        variant="primary"
                        isLoading={isThisActing && actingChange?.kind === 'apply'}
                        isDisabled={Boolean(actingChange)}
                        onClick={() => void handleStagedAction(change, 'apply')}
                      />
                      <Button
                        label="Discard"
                        size="sm"
                        variant="destructive"
                        isLoading={isThisActing && actingChange?.kind === 'discard'}
                        isDisabled={Boolean(actingChange)}
                        onClick={() => void handleStagedAction(change, 'discard')}
                      />
                    </HStack>
                  </VStack>
                );
              })}
            </VStack>
          )}
        </VStack>
      ) : tab === 'workflows' ? (
        <VStack gap={3}>
          <HStack align="center" justify="between" wrap="wrap" gap={2}>
            <Heading level={4}>Workflow presets</Heading>
            <HStack gap={2} wrap="wrap">
              <Button
                label="Refresh"
                size="sm"
                variant="secondary"
                isLoading={loadingPresets}
                isDisabled={savingPreset || Boolean(runningPresetId)}
                onClick={() => void loadPresets()}
              />
              <Button
                label={showCreateForm ? 'Close form' : 'New preset'}
                size="sm"
                variant="secondary"
                isDisabled={savingPreset}
                onClick={() => {
                  setShowCreateForm(prev => !prev);
                  setPresetsError(null);
                }}
              />
            </HStack>
          </HStack>

          {presetsError && (
            <Banner
              status="error"
              title="Workflow presets"
              description={presetsError}
              isDismissable
              dismissLabel="Dismiss"
              onDismiss={() => setPresetsError(null)}
            />
          )}

          {presetsNotice && (
            <Banner
              status="success"
              title="Workflow presets"
              description={presetsNotice}
              isDismissable
              dismissLabel="Dismiss"
              onDismiss={() => setPresetsNotice(null)}
            />
          )}

          {showCreateForm && (
            <VStack gap={2}>
              <Divider />
              <Heading level={5}>New workflow preset</Heading>
              <TextInput
                label="Name"
                size="sm"
                isRequired
                value={draft.name}
                isDisabled={savingPreset}
                onChange={name => setDraft({ ...draft, name })}
              />
              <HStack gap={2} wrap="wrap">
                <Selector
                  label="Engine"
                  size="sm"
                  value={draft.engine}
                  isDisabled={savingPreset}
                  options={VALID_ENGINES.map(e => ({ value: e, label: e }))}
                  onChange={v => { if (v) setDraft({ ...draft, engine: v as WorkflowEngine }); }}
                />
                <Selector
                  label="Mode"
                  size="sm"
                  value={draft.mode}
                  isDisabled={savingPreset}
                  options={VALID_MODES.map(m => ({ value: m, label: m }))}
                  onChange={v => { if (v) setDraft({ ...draft, mode: v as WorkflowMode }); }}
                />
              </HStack>
              <HStack gap={2} wrap="wrap">
                <Selector
                  label="Persona"
                  size="sm"
                  isOptional
                  hasClear
                  placeholder="None"
                  value={draft.personaId}
                  isDisabled={savingPreset}
                  options={personas.map(p => ({ value: p.id, label: p.name }))}
                  onChange={personaId => setDraft({ ...draft, personaId })}
                />
                <TextInput
                  label="Max model calls (1–100)"
                  size="sm"
                  inputMode="numeric"
                  value={draft.maxModelCalls}
                  isDisabled={savingPreset}
                  onChange={maxModelCalls => setDraft({ ...draft, maxModelCalls })}
                />
              </HStack>
              <TextArea
                label="Prompt template"
                size="sm"
                rows={3}
                isRequired
                description="Use {prompt} where your run prompt should be inserted."
                value={draft.promptTemplate}
                isDisabled={savingPreset}
                onChange={promptTemplate => setDraft({ ...draft, promptTemplate })}
              />
              <HStack gap={2} wrap="wrap">
                <Button
                  label="Cancel"
                  size="sm"
                  variant="secondary"
                  isDisabled={savingPreset}
                  onClick={() => {
                    setShowCreateForm(false);
                    setDraft(emptyDraft);
                    setPresetsError(null);
                  }}
                />
                <Button
                  label="Save preset"
                  size="sm"
                  variant="primary"
                  isLoading={savingPreset}
                  isDisabled={savingPreset || !presetDraftCheck.ok}
                  onClick={() => void handleSavePreset()}
                />
              </HStack>
              <Divider />
            </VStack>
          )}

          <TextArea
            label="Prompt to run"
            size="sm"
            rows={2}
            placeholder="Enter prompt for a workflow preset..."
            value={runPrompt}
            isDisabled={Boolean(runningPresetId)}
            onChange={setRunPrompt}
          />
          <TextInput
            label="Workspace path"
            size="sm"
            isOptional
            placeholder="Optional absolute path (for agent engine)"
            value={runWorkspace}
            isDisabled={Boolean(runningPresetId)}
            onChange={setRunWorkspace}
          />

          {runOutput && (
            <VStack gap={2}>
              <HStack align="center" justify="between" wrap="wrap" gap={2}>
                <Heading level={5}>Output · {runOutput.presetName}</Heading>
                <Button label="Clear" size="sm" variant="ghost" onClick={() => setRunOutput(null)} />
              </HStack>
              <TextArea label="Result" isLabelHidden value={runOutput.text} isReadOnly rows={8} />
            </VStack>
          )}

          {loadingPresets && presets.length === 0 ? (
            <Text size="sm" color="secondary">Loading workflow presets…</Text>
          ) : presets.length === 0 ? (
            <Text size="sm" color="secondary">No workflow presets saved yet.</Text>
          ) : (
            <VStack gap={3}>
              {presets.map((preset, idx) => {
                const personaLabel = preset.persona_id
                  ? personas.find(p => p.id === preset.persona_id)?.name ?? preset.persona_id
                  : null;
                return (
                  <VStack key={preset.id} gap={1}>
                    {idx > 0 && <Divider />}
                    <HStack align="center" justify="between" wrap="wrap" gap={2}>
                      <Heading level={5}>{preset.name}</Heading>
                      <HStack gap={1} wrap="wrap">
                        <Token label={preset.engine} size="sm" color="blue" />
                        <Token label={preset.mode} size="sm" />
                        <Token label={`${preset.max_model_calls} calls`} size="sm" />
                        {personaLabel && <Token label={personaLabel} size="sm" color="gray" />}
                      </HStack>
                    </HStack>
                    <Text size="sm" color="secondary">{preset.prompt_template}</Text>
                    <HStack gap={2} wrap="wrap">
                      <Button
                        label="Run"
                        size="sm"
                        variant="primary"
                        isLoading={runningPresetId === preset.id}
                        isDisabled={isBusy || Boolean(runningPresetId) || !runPrompt.trim()}
                        onClick={() => void handleRunPreset(preset)}
                      />
                      <Button
                        label="Delete"
                        size="sm"
                        variant="destructive"
                        isDisabled={Boolean(runningPresetId) || isDeletingPreset}
                        onClick={() => setDeletingPreset(preset)}
                      />
                    </HStack>
                  </VStack>
                );
              })}
            </VStack>
          )}

          <AlertDialog
            isOpen={deletingPreset !== null}
            onOpenChange={open => { if (!open && !isDeletingPreset) setDeletingPreset(null); }}
            title="Delete workflow preset?"
            description={deletingPreset?.name ?? ''}
            actionLabel="Delete preset"
            cancelLabel="Cancel"
            actionVariant="destructive"
            isActionLoading={isDeletingPreset}
            onAction={() => void handleDeletePreset()}
          />
        </VStack>
      ) : (
        <VStack gap={3}>
          <HStack align="center" justify="between" wrap="wrap" gap={2}>
            <Heading level={4}>Approvals</Heading>
            <Button
              label="Refresh"
              size="sm"
              variant="secondary"
              isLoading={loadingApprovals}
              isDisabled={Boolean(actingApproval)}
              onClick={() => void loadApprovals()}
            />
          </HStack>

          <TextInput
            label="Decision reason"
            size="sm"
            isOptional
            placeholder="Optional note recorded on approve or deny"
            value={approvalReason}
            isDisabled={loadingApprovals || Boolean(actingApproval)}
            onChange={setApprovalReason}
          />

          {approvalsError && (
            <Banner
              status="error"
              title="Approvals"
              description={approvalsError}
              isDismissable
              dismissLabel="Dismiss"
              onDismiss={() => setApprovalsError(null)}
            />
          )}

          {approvalsNotice && (
            <Banner
              status="success"
              title="Approvals"
              description={approvalsNotice}
              isDismissable
              dismissLabel="Dismiss"
              onDismiss={() => setApprovalsNotice(null)}
            />
          )}

          {loadingApprovals && approvals.length === 0 ? (
            <Text size="sm" color="secondary">Loading pending approvals…</Text>
          ) : approvals.length === 0 ? (
            <Text size="sm" color="secondary">No pending approval requests.</Text>
          ) : (
            <VStack gap={3}>
              {approvals.map((item, idx) => {
                const isThisActing = actingApproval?.id === item.id;
                return (
                  <VStack key={item.id} gap={2}>
                    {idx > 0 && <Divider />}
                    <HStack align="center" justify="between" wrap="wrap" gap={2}>
                      <Code>{item.tool_name}</Code>
                      <HStack gap={1} wrap="wrap">
                        <Token label={item.status} size="sm" />
                        {item.conversation_id && <Token label={item.conversation_id} size="sm" color="gray" />}
                      </HStack>
                    </HStack>
                    <CodeBlock
                      code={item.args_summary || '(no arguments)'}
                      language="text"
                      title={item.id}
                      hasLanguageLabel={false}
                      isWrapped
                      maxHeight={140}
                      width="100%"
                      size="sm"
                      container="section"
                    />
                    <Text size="sm" color="secondary">
                      Expires {new Date(item.expires_at * 1000).toLocaleTimeString()}
                    </Text>
                    <HStack gap={2} wrap="wrap">
                      <Button
                        label="Approve"
                        size="sm"
                        variant="primary"
                        isLoading={isThisActing && actingApproval?.decision === 'approve'}
                        isDisabled={Boolean(actingApproval)}
                        onClick={() => void handleApprovalDecision(item, 'approve')}
                      />
                      <Button
                        label="Deny"
                        size="sm"
                        variant="destructive"
                        isLoading={isThisActing && actingApproval?.decision === 'deny'}
                        isDisabled={Boolean(actingApproval)}
                        onClick={() => void handleApprovalDecision(item, 'deny')}
                      />
                    </HStack>
                  </VStack>
                );
              })}
            </VStack>
          )}
        </VStack>
      )}
    </VStack>
  );
}
