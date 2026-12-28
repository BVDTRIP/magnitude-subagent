export interface ToolCallItem {
  name: string;
  args?: Record<string, unknown>;
  status?: 'complete' | 'running' | 'error';
}

export interface ChildResultItem {
  trajectory_id: string;
  parent_trajectory_id?: string;
  text: string;
  status: 'completed' | 'incomplete';
}

export interface LiveProgress {
  phase?: string;
  tool_calls?: ToolCallItem[];
  thought_chars?: number;
  thought_preview?: string;
  text_chars?: number;
  text_preview?: string;
  last_activity_seconds_ago?: number;
}

export interface Turn {
  prompt: string;
  text: string;
  tool_calls?: ToolCallItem[];
  child_results?: ChildResultItem[];
  model?: string;
  mode?: string;
  sandbox_active?: boolean;
  elapsed_seconds?: number;
  timestamp?: number;
}

export type ChatPanel = 'chat' | 'integrations' | 'models' | 'memory' | 'workspace';

export interface InstalledModel {
  id: string;
  name?: string;
  status?: string;
  profile?: unknown;
}

export interface SessionSummary {
  conversation_id: string;
  model?: string;
  mode?: string;
  workspace?: string;
  turn_count?: number;
  last_prompt?: string;
}

export type ConversationExportResult = 'success' | 'failed';

/**
 * MCP Apps `McpUiDownloadFileResult` only defines `isError?: boolean` and does
 * not distinguish user cancellation from host denial or I/O failure.
 */
export function classifyDownloadFileOutcome(
  outcome: { isError?: boolean } | null | undefined,
): ConversationExportResult {
  return outcome?.isError ? 'failed' : 'success';
}

export function updateConversationExportSelection(selectedIds: string[], requestedIds: string[]): string[] {
  const next: string[] = [];
  for (const id of requestedIds) {
    if (!next.includes(id) && next.length < 100) next.push(id);
  }
  return next;
}

export function toggleConversationExportSelection(
  selectedIds: string[],
  conversationId: string,
  checked: boolean,
): string[] {
  if (!checked) return selectedIds.filter(id => id !== conversationId);
  if (selectedIds.includes(conversationId) || selectedIds.length >= 100) return selectedIds;
  return [...selectedIds, conversationId];
}

export interface MismatchRetryState {
  conversationId: string;
  message: string;
  expectedModel: string;
  projectMemoryQuery?: string;
}

export interface ComposerStatus {
  type: 'error' | 'warning';
  message?: string;
}

export type ToolPayloadOutcome = 'view' | 'running' | 'completed' | 'error' | 'unknown';

export type ColorMode = 'light' | 'dark' | 'system';

export interface DocumentThemeTarget {
  documentElement?: {
    dataset?: { theme?: string };
    style?: { colorScheme?: string };
  } | null;
}

export function resolveInitialColorMode(
  doc: DocumentThemeTarget | null = typeof document !== 'undefined' ? document : null,
): ColorMode {
  const root = doc?.documentElement;
  if (!root) return 'system';
  const dataTheme = root.dataset?.theme?.trim().toLowerCase();
  if (dataTheme === 'light' || dataTheme === 'dark') {
    return dataTheme;
  }
  const colorScheme = root.style?.colorScheme?.trim().toLowerCase();
  if (colorScheme === 'light' || colorScheme === 'dark') {
    return colorScheme;
  }
  return 'system';
}

export function formatConnectError(error: unknown): string {
  const detail =
    error instanceof Error
      ? error.message.trim()
      : typeof error === 'string'
        ? error.trim()
        : error != null
          ? String(error).trim()
          : '';
  return detail
    ? `Failed to connect to Magnitude host: ${detail}`
    : 'Failed to connect to Magnitude host. Reload the panel to retry.';
}

export function shortModel(id: string | undefined | null): string {
  if (!id) return 'No model';
  const last = id.split('/').pop() || id;
  return last.replace(/\.gguf$/i, '').slice(0, 42);
}

export function formatLiveRunDescription(params: {
  model?: string | null;
  activeModel?: string | null;
  elapsedSeconds: number;
  lastActivitySecondsAgo?: number;
  toolCallCount?: number;
}): string {
  const {
    model,
    activeModel,
    elapsedSeconds,
    lastActivitySecondsAgo,
    toolCallCount = 0,
  } = params;
  return [
    shortModel(model || activeModel),
    `${elapsedSeconds.toFixed(1)}s`,
    typeof lastActivitySecondsAgo === 'number'
      ? `last event ${lastActivitySecondsAgo}s ago`
      : '',
    toolCallCount > 0 ? `${toolCallCount} ${toolCallCount === 1 ? 'tool' : 'tools'}` : '',
  ]
    .filter(Boolean)
    .join(' · ');
}

export function summarizeArgsTarget(args?: Record<string, unknown>): string {
  if (!args || typeof args !== 'object') return '';
  for (const key of ['file_path', 'directory_path', 'path', 'command_line', 'CommandLine', 'query']) {
    const val = args[key];
    if (typeof val === 'string' && val.trim()) {
      return val.length > 64 ? `...${val.slice(-61)}` : val;
    }
  }
  const keys = Object.keys(args);
  return keys.length ? keys.join(', ') : '';
}

export function extractResultPayload(result: unknown): Record<string, any> | null {
  if (!result || typeof result !== 'object') return null;
  const record = result as Record<string, any>;
  if (
    record.structuredContent &&
    typeof record.structuredContent === 'object' &&
    !Array.isArray(record.structuredContent)
  ) {
    return record.structuredContent as Record<string, any>;
  }
  const firstText = Array.isArray(record.content)
    ? record.content.find((c: any) => c?.type === 'text')?.text
    : undefined;
  if (typeof firstText === 'string') {
    try {
      const parsed = JSON.parse(firstText);
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        return parsed as Record<string, any>;
      }
      return { text: firstText };
    } catch {
      return { text: firstText };
    }
  }
  return null;
}

export function resolveTargetSessionId(params: {
  keepSelected: boolean;
  isNewChatDraft: boolean;
  currentSelectedId: string | null;
  sessions: SessionSummary[];
}): string | null {
  const { keepSelected, isNewChatDraft, currentSelectedId, sessions } = params;
  if (keepSelected && isNewChatDraft) {
    return null;
  }
  if (keepSelected && currentSelectedId) {
    const exists = sessions.some((s) => s.conversation_id === currentSelectedId);
    if (exists) {
      return currentSelectedId;
    }
  }
  return sessions[0]?.conversation_id || null;
}

export function mergeCompletedTurn(prev: Turn[], turn: Turn): Turn[] {
  const last = prev[prev.length - 1];
  if (last && last.prompt === turn.prompt && last.text === turn.text) {
    return prev;
  }
  return [...prev, turn];
}

export function parseChildResults(value: unknown): ChildResultItem[] {
  if (!Array.isArray(value)) return [];
  return value
    .filter(
      (result): result is Record<string, unknown> =>
        result !== null && typeof result === 'object' && !Array.isArray(result) &&
        typeof result.trajectory_id === 'string' && typeof result.text === 'string' &&
        (result.status === 'completed' || result.status === 'incomplete'),
    )
    .map((result) => ({
      trajectory_id: result.trajectory_id as string,
      parent_trajectory_id:
        typeof result.parent_trajectory_id === 'string' ? result.parent_trajectory_id : undefined,
      text: result.text as string,
      status: result.status as 'completed' | 'incomplete',
    }));
}

export function createCompletedTurn(prompt: string | null | undefined, payload: Record<string, unknown>): Turn {
  return {
    prompt: prompt || '(delegated prompt)',
    text: typeof payload.text === 'string' ? payload.text : '',
    tool_calls: Array.isArray(payload.tool_calls) ? payload.tool_calls : [],
    child_results: parseChildResults(payload.child_results),
    model: typeof payload.model === 'string' ? payload.model : undefined,
    sandbox_active: typeof payload.sandbox_active === 'boolean' ? payload.sandbox_active : undefined,
    elapsed_seconds: typeof payload.elapsed_seconds === 'number' ? payload.elapsed_seconds : undefined,
  };
}

export function createPartialTurn(prompt: string | null | undefined, payload: Record<string, unknown>): Turn {
  const toolCalls: NonNullable<Turn['tool_calls']> = Array.isArray(payload.tool_calls)
    ? payload.tool_calls
        .filter(
          (call): call is Record<string, unknown> =>
            call !== null && typeof call === 'object' && !Array.isArray(call) && typeof call.name === 'string',
        )
        .map((call) => ({
          name: call.name as string,
          args:
            call.args !== null && typeof call.args === 'object' && !Array.isArray(call.args)
              ? (call.args as Record<string, unknown>)
              : undefined,
          status:
            call.status === 'complete' || call.status === 'running' || call.status === 'error'
              ? call.status
              : 'error' as const,
        }))
    : [];

  return {
    prompt: prompt || '(delegated prompt)',
    text: typeof payload.text === 'string' ? payload.text : '',
    tool_calls: toolCalls,
    child_results: parseChildResults(payload.child_results),
    model: typeof payload.model === 'string' ? payload.model : undefined,
    sandbox_active: typeof payload.sandbox_active === 'boolean' ? payload.sandbox_active : undefined,
    elapsed_seconds: typeof payload.elapsed_seconds === 'number' ? payload.elapsed_seconds : undefined,
  };
}

export function classifyToolPayloadOutcome(
  data: Record<string, any> | null,
): ToolPayloadOutcome {
  if (!data || typeof data !== 'object') {
    return 'unknown';
  }
  if (data.view === 'magnitude_chat') {
    return 'view';
  }
  if (data.status === 'running') {
    return 'running';
  }
  if (data.status === 'completed') {
    return 'completed';
  }
  if (
    data.status === 'failed' ||
    data.status === 'error' ||
    data.status === 'busy' ||
    data.status === 'cancelled'
  ) {
    return 'error';
  }
  return 'unknown';
}

export function shouldClearErrorOnPayloadOutcome(outcome: ToolPayloadOutcome): boolean {
  return outcome === 'view' || outcome === 'completed';
}

export function triggerIdleSync(
  params: {
    visibilityState: string;
    runningTaskId: string | null;
    sending: boolean;
    switchingModel: boolean;
  },
  refreshSessions: (keepSelected: boolean, updateTranscript: boolean) => unknown,
): boolean {
  if (
    params.visibilityState !== 'visible' ||
    params.runningTaskId ||
    params.sending ||
    params.switchingModel
  ) {
    return false;
  }
  void refreshSessions(true, false);
  return true;
}

export function isTerminalCancellationResult(data: { status?: unknown } | null): boolean {
  const status = data?.status;
  return status === 'cancelled' || status === 'completed' || status === 'failed';
}

export function restoreDraftOnFailure(
  currentDraft: string,
  failedMessage: string | null | undefined,
): string {
  if (!failedMessage || !failedMessage.trim()) {
    return currentDraft;
  }
  return currentDraft.trim() === '' ? failedMessage : currentDraft;
}

export function deriveComposerStatus(params: {
  magnitudeStatus: 'loading' | 'ok' | 'error';
  switchingModel: boolean;
  errorText: string | null;
}): ComposerStatus | undefined {
  const { magnitudeStatus, switchingModel, errorText } = params;
  if (magnitudeStatus === 'error') {
    return {
      type: 'error',
      message:
        errorText && errorText.trim()
          ? errorText.trim()
          : 'Magnitude service is offline. Start Magnitude and refresh.',
    };
  }
  if (switchingModel) {
    return {
      type: 'warning',
      message: 'Switching local model... composer will resume once loaded.',
    };
  }
  return undefined;
}

export const BASE_POLL_DELAY_MS = 2000;
export const DEFAULT_MAX_POLL_RETRIES = 3;

export function computeNextPollDelayMs(
  consecutiveErrors: number,
  maxRetries = DEFAULT_MAX_POLL_RETRIES,
): number | null {
  const safeMaxRetries = Math.max(0, Math.floor(maxRetries));
  const safeErrors = Math.max(0, Math.floor(consecutiveErrors));
  if (safeErrors >= safeMaxRetries) {
    return null;
  }
  return BASE_POLL_DELAY_MS * 2 ** safeErrors;
}

export type ChatDelegation = 'off' | 'researcher' | 'planner' | 'reviewer' | 'qa' | 'both';

export const chatDelegationChoices: { value: ChatDelegation; label: string }[] = [
  { value: 'off', label: 'Off' },
  { value: 'researcher', label: 'Researcher' },
  { value: 'planner', label: 'Planner' },
  { value: 'reviewer', label: 'Reviewer' },
  { value: 'qa', label: 'QA' },
  { value: 'both', label: 'Researcher + reviewer' },
];

export function newChatDelegationArgs(choice: ChatDelegation): {
  enable_subagents: boolean;
  subagent_roles?: string[];
} {
  if (choice === 'off') return { enable_subagents: false };
  return {
    enable_subagents: true,
    subagent_roles: choice === 'both' ? ['researcher', 'reviewer'] : [choice],
  };
}

export function sessionDelegationLabel(meta: Record<string, unknown> | null): string {
  if (meta?.enable_subagents === false) return 'Sub-agents: off';
  if (meta?.enable_subagents !== true) return 'Sub-agents: session settings';
  const roles = meta.subagent_roles;
  if (roles == null) return 'Sub-agents: default roles';
  if (!Array.isArray(roles) || !roles.length || roles.some(role =>
    !['researcher', 'planner', 'reviewer', 'qa', 'coder'].includes(role))) {
    return 'Sub-agents: invalid session settings';
  }
  return 'Sub-agents: ' + roles.join(', ');
}
