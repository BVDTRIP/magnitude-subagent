import { useCallback, useEffect, useRef, useState } from 'react';
import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from '@modelcontextprotocol/ext-apps';

import { Theme } from '@astryxdesign/core/theme';
import { AppShell } from '@astryxdesign/core/AppShell';
import { LayerProvider } from '@astryxdesign/core/Layer';
import {
  Layout,
  LayoutContent,
  StackItem,
  VStack,
} from '@astryxdesign/core/Layout';
import {
  ChatComposer,
  ChatLayout,
} from '@astryxdesign/core/Chat';
import { Banner } from '@astryxdesign/core/Banner';
import { Dialog } from '@astryxdesign/core/Dialog';
import { Text } from '@astryxdesign/core/Text';
import { TextArea } from '@astryxdesign/core/TextArea';
import { TextInput } from '@astryxdesign/core/TextInput';
import { Switch } from '@astryxdesign/core/Switch';
import { Button } from '@astryxdesign/core/Button';
import { useToast } from '@astryxdesign/core/Toast';

import { createResponseGate } from './responseGate';
import { themes, defaultThemeSlug } from './astryx-themes';
import type { ChatPersona } from './components/PersonaEditor';
import { TranscriptImportDialog } from './components/TranscriptImportDialog';
import { ChatHeader } from './components/ChatHeader';
import { ProjectMemoryPanel, type MemoryTool } from './components/ProjectMemoryPanel';
import { IntegrationsPanel } from './components/IntegrationsPanel';
import { ModelCatalogPanel } from './components/ModelCatalogPanel';
import { WorkspacePanel } from './components/WorkspacePanel';
import { ChatTranscript } from './components/ChatTranscript';
import { LiveRunBanner } from './components/LiveRunBanner';
import {
  isTerminalCancellationResult,
  classifyToolPayloadOutcome,
  createCompletedTurn,
  createPartialTurn,
  computeNextPollDelayMs,
  deriveComposerStatus,
  extractResultPayload,
  formatConnectError,
  mergeCompletedTurn,
  newChatDelegationArgs,
  sessionDelegationLabel,
  shouldClearErrorOnPayloadOutcome,
  classifyDownloadFileOutcome,
  type ChatDelegation,
  type ChatPanel,
  type ConversationExportResult,
  resolveInitialColorMode,
  resolveTargetSessionId,
  restoreDraftOnFailure,
  shortModel,
  triggerIdleSync,
  type ColorMode,
  type InstalledModel,
  type LiveProgress,
  type MismatchRetryState,
  type SessionSummary,
  type Turn,
} from './chatState';

export default function MagnitudeChatPage() {
  const [colorMode, setColorMode] = useState<ColorMode>(() => resolveInitialColorMode());

  return (
    <Theme theme={themes[defaultThemeSlug]} mode={colorMode}>
      <LayerProvider toast={{ position: 'bottomEnd', maxVisible: 3 }}>
        <MagnitudeChatWorkspace onColorModeChange={setColorMode} />
      </LayerProvider>
    </Theme>
  );
}

interface MagnitudeChatWorkspaceProps {
  onColorModeChange: (mode: ColorMode) => void;
}

function MagnitudeChatWorkspace({ onColorModeChange }: MagnitudeChatWorkspaceProps) {
  const showToast = useToast();
  const appRef = useRef<App | null>(null);
  const pollTimerRef = useRef<number | null>(null);
  const pollErrorsRef = useRef<number>(0);
  const chatScrollRef = useRef<HTMLElement | null>(null);

  const [magnitudeStatus, setMagnitudeStatus] = useState<'loading' | 'ok' | 'error'>('loading');
  const [activeModel, setActiveModel] = useState<string>('');
  const [installedModels, setInstalledModels] = useState<InstalledModel[]>([]);
  const [switchingModel, setSwitchingModel] = useState<boolean>(false);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [selectedConversationId, setSelectedConversationId] = useState<string | null>(null);
  const [selectedMeta, setSelectedMeta] = useState<Record<string, unknown> | null>(null);
  const [transcript, setTranscript] = useState<Turn[]>([]);
  const [runningTaskId, setRunningTaskId] = useState<string | null>(null);
  const [runningModel, setRunningModel] = useState<string | null>(null);
  const [runningElapsed, setRunningElapsed] = useState<number>(0);
  const [runningProgress, setRunningProgress] = useState<LiveProgress | null>(null);
  const [pendingPrompt, setPendingPrompt] = useState<string | null>(null);
  const [sending, setSending] = useState<boolean>(false);
  const [cancelling, setCancelling] = useState<boolean>(false);
  const [errorText, setErrorText] = useState<string | null>(null);
  const [mismatchRetry, setMismatchRetry] = useState<MismatchRetryState | null>(null);
  const [retryingMismatch, setRetryingMismatch] = useState<boolean>(false);
  const [draft, setDraft] = useState<string>('');
  const [importOpen, setImportOpen] = useState(false);
  const [exportingSession, setExportingSession] = useState(false);
  const [exportPreview, setExportPreview] = useState<{ filename: string; content: string } | null>(null);
  const [newChatWorkspace, setNewChatWorkspace] = useState('');
  const [memoryDraft, setMemoryDraft] = useState<{ conversationId: string | null; query: string } | null>(null);
  const [activePanel, setActivePanel] = useState<ChatPanel>('chat');
  const [personaError, setPersonaError] = useState<string | null>(null);
  const [personas, setPersonas] = useState<ChatPersona[]>([]);
  const [newChatPersonaId, setNewChatPersonaId] = useState<string | null>(null);
  const [newChatDelegation, setNewChatDelegation] = useState<ChatDelegation>('off');
  const [newChatSmartRouting, setNewChatSmartRouting] = useState<boolean>(false);
  const loadIntegrations = useCallback(async () => {
    const app = appRef.current;
    if (!app) throw new Error('MCP app not connected');
    const result = await app.callServerTool({name: 'magnitude_ui_integrations', arguments: {}});
    if (appRef.current !== app) throw new Error('MCP app changed');
    return extractResultPayload(result);
  }, []);

  const selectedIdRef = useRef<string | null>(null);
  const [selectionGate] = useState(createResponseGate);
  const [sessionLoadGate] = useState(createResponseGate);
  const [refreshGate] = useState(createResponseGate);
  const [runGate] = useState(createResponseGate);
  const [pollGate] = useState(createResponseGate);
  const activeTaskRef = useRef<string | null>(null);
  const runSelectionRef = useRef(selectionGate.capture());
  const cancelRequestRef = useRef<object | null>(null);

  const updateSelection = useCallback((conversationId: string | null) => {
    setMemoryDraft(current => current?.conversationId === conversationId ? current : null);
    if (selectedIdRef.current !== conversationId) {
      selectedIdRef.current = conversationId;
      setSelectedConversationId(conversationId);
      setSelectedMeta(null);
      setTranscript([]);
    }
  }, []);
  const isNewChatDraftRef = useRef<boolean>(false);
  const pendingPromptRef = useRef<string | null>(null);
  const sendingRef = useRef<boolean>(false);
  const updatePendingPrompt = useCallback((prompt: string | null) => {
    pendingPromptRef.current = prompt;
    setPendingPrompt(prompt);
  }, []);
  const updateSending = useCallback((value: boolean) => {
    sendingRef.current = value;
    setSending(value);
  }, []);

  const stopPolling = useCallback(() => {
    pollGate.invalidate();
    if (pollTimerRef.current !== null) {
      window.clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  }, [pollGate]);

  const finishRun = useCallback(() => {
    runGate.invalidate();
    activeTaskRef.current = null;
    cancelRequestRef.current = null;
    pollErrorsRef.current = 0;
    setCancelling(false);
    setRunningTaskId(null);
    setRunningElapsed(0);
    setRunningProgress(null);
    updateSending(false);
    stopPolling();
  }, [runGate, stopPolling, updateSending]);

  const beginRun = useCallback(() => {
    finishRun();
    runSelectionRef.current = selectionGate.capture();
    return runGate.begin();
  }, [finishRun, runGate, selectionGate]);

  const loadSession = useCallback(async (conversationId: string) => {
    const app = appRef.current;
    if (!app) return;
    const selectionIsCurrent = selectionGate.capture();
    const loadIsCurrent = sessionLoadGate.begin();
    const isCurrent = () => selectionIsCurrent() && loadIsCurrent() && appRef.current === app;
    try {
      const res = await app.callServerTool({
        name: 'magnitude_ui_get_session',
        arguments: { conversation_id: conversationId },
      });
      if (!isCurrent()) return;
      const data = extractResultPayload(res);
      if (data?.status === 'ok') {
        isNewChatDraftRef.current = false;
        updateSelection(conversationId);
        setSelectedMeta(data.meta || null);
        setTranscript(Array.isArray(data.transcript) ? data.transcript : []);
        setErrorText(null);
      }
    } catch (err) {
      if (!isCurrent()) return;
      setErrorText(`Failed to load transcript: ${err instanceof Error ? err.message : String(err)}`);
    }
  }, [selectionGate, sessionLoadGate, updateSelection]);

  const handleSelectSession = useCallback((conversationId: string) => {
    selectionGate.invalidate();
    isNewChatDraftRef.current = false;
    updateSelection(conversationId);
    setMismatchRetry(null);
    return loadSession(conversationId);
  }, [loadSession, selectionGate, updateSelection]);

  const schedulePollRef = useRef<(taskId: string, delayMs?: number) => void>(() => {});

  const refreshSessions = useCallback(
    async (keepSelected = true, updateTranscript = true) => {
      const app = appRef.current;
      if (!app) return;
      const refreshIsCurrent = refreshGate.begin();
      const selectionIsCurrent = selectionGate.capture();
      const runIsCurrent = runGate.capture();
      const isCurrent = () => refreshIsCurrent() && appRef.current === app;
      try {
        const res = await app.callServerTool({
          name: 'magnitude_ui_list_sessions',
          arguments: {},
        });
        if (!isCurrent()) return;
        const data = extractResultPayload(res);
        if (!data) throw new Error('Empty status response');

        if (data.magnitude?.status === 'ok') {
          setMagnitudeStatus('ok');
          setActiveModel(data.magnitude.default_model || '');
          setInstalledModels(Array.isArray(data.magnitude.installed_models) ? data.magnitude.installed_models : []);
        } else if (data.magnitude?.error) {
          setMagnitudeStatus('error');
          setErrorText(data.magnitude.detail || data.magnitude.error);
        }

        const nextPersonas = Array.isArray(data.personas) ? data.personas : [];
        setPersonas(nextPersonas);
        setPersonaError(typeof data.persona_error === 'string' ? data.persona_error : null);
        setNewChatPersonaId(current => nextPersonas.some(persona => persona.id === current) ? current : null);

        const nextSessions: SessionSummary[] = Array.isArray(data.sessions) ? data.sessions : [];
        setSessions(nextSessions);

        const taskId = data.busy?.active_task_id;
        if (runIsCurrent() && taskId && !String(taskId).startsWith('res-') &&
            activeTaskRef.current !== taskId && !sendingRef.current) {
          beginRun();
          activeTaskRef.current = taskId;
          setRunningTaskId(taskId);
          setRunningModel(data.busy.active_model || data.magnitude?.default_model || '');
          schedulePollRef.current(taskId);
        }

        if (!updateTranscript || !selectionIsCurrent()) return;
        const targetId = resolveTargetSessionId({
          keepSelected,
          isNewChatDraft: isNewChatDraftRef.current,
          currentSelectedId: selectedIdRef.current,
          sessions: nextSessions,
        });
        updateSelection(targetId);
        if (targetId) {
          await loadSession(targetId);
        }
      } catch (err) {
        if (!isCurrent()) return;
        setMagnitudeStatus('error');
        setErrorText(`Failed to load sessions: ${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [beginRun, loadSession, refreshGate, runGate, selectionGate, updateSelection],
  );

  const callProjectMemory = useCallback(async (name: MemoryTool, args: Record<string, unknown>) => {
    const app = appRef.current;
    if (!app) throw new Error('The chat is disconnected.');
    const result = extractResultPayload(await app.callServerTool({ name, arguments: args }));
    if (result?.status !== 'ok') throw new Error(result?.detail || 'The server did not confirm the memory operation.');
    return result;
  }, []);

  const callWorkspaceTool = useCallback(async (name: string, args: Record<string, unknown>) => {
    const app = appRef.current;
    if (!app) throw new Error('The chat is disconnected.');
    return extractResultPayload(await app.callServerTool({ name, arguments: args }));
  }, []);

  const mutatePersona = useCallback(async (
    tool: 'magnitude_save_persona' | 'magnitude_delete_persona',
    args: Record<string, unknown>,
  ) => {
    const app = appRef.current;
    if (!app) throw new Error('The chat is disconnected.');
    const result = extractResultPayload(await app.callServerTool({ name: tool, arguments: args }));
    if (result?.status !== 'ok') {
      throw new Error(result?.detail || 'The server did not confirm the persona change.');
    }
    await refreshSessions(true, false);
  }, [refreshSessions]);

  const applyPayload = useCallback(
    async (data: Record<string, any>, mayApplyViewSelection = true, projectMemoryQuery?: string) => {
      const outcome = classifyToolPayloadOutcome(data);
      if (shouldClearErrorOnPayloadOutcome(outcome)) {
        setErrorText(null);
      }

      if (outcome === 'view') {
        if (data.magnitude?.status === 'ok') {
          setMagnitudeStatus('ok');
          setActiveModel(data.magnitude.default_model || '');
          setInstalledModels(Array.isArray(data.magnitude.installed_models) ? data.magnitude.installed_models : []);
        } else if (data.magnitude?.error) {
          setMagnitudeStatus('error');
          setErrorText(data.magnitude.detail || data.magnitude.error);
        }
        setSessions(Array.isArray(data.sessions) ? data.sessions : []);
        if (mayApplyViewSelection) {
          selectionGate.invalidate();
          if (data.selected_conversation_id) {
            isNewChatDraftRef.current = false;
          }
          updateSelection(data.selected_conversation_id || null);
          setSelectedMeta(data.selected_meta || null);
          setTranscript(Array.isArray(data.transcript) ? data.transcript : []);
        }
        if (data.busy?.active_task_id && !String(data.busy.active_task_id).startsWith('res-')) {
          if (activeTaskRef.current !== data.busy.active_task_id && !sendingRef.current) {
            beginRun();
          }
          activeTaskRef.current = data.busy.active_task_id;
          setRunningTaskId(data.busy.active_task_id);
          setRunningModel(data.busy.active_model || data.magnitude?.default_model || '');
          schedulePollRef.current(data.busy.active_task_id);
        }
        return;
      }

      if (outcome === 'running') {
        const tid = data.task_id || null;
        setMismatchRetry(null);
        activeTaskRef.current = tid;
        setRunningTaskId(tid);
        setRunningModel(data.model || null);
        setRunningElapsed(Number(data.elapsed_seconds || 0));
        if (data.progress && typeof data.progress === 'object') {
          setRunningProgress(data.progress);
        }
        if (data.model) {
          setMagnitudeStatus('ok');
          setActiveModel(data.model);
        }
        if (tid) {
          schedulePollRef.current(tid);
        }
        return;
      }

      if (outcome === 'completed') {
        const completedPrompt = pendingPromptRef.current;
        const mayUpdateSelection = runSelectionRef.current();
        finishRun();
        updatePendingPrompt(null);
        setMismatchRetry(null);
        if (data.model) {
          setMagnitudeStatus('ok');
          setActiveModel(data.model);
        }
        const convId = data.conversation_id;
        if (convId && mayUpdateSelection) {
          isNewChatDraftRef.current = false;
          selectionGate.invalidate();
          updateSelection(convId);
          const syntheticTurn = createCompletedTurn(completedPrompt, data);
          setTranscript((prev) => mergeCompletedTurn(prev, syntheticTurn));
        }
        if (convId) await refreshSessions(true, mayUpdateSelection);
        return;
      }

      if (outcome === 'error') {
        const failedPrompt = pendingPromptRef.current;
        const mayUpdateSelection = runSelectionRef.current();
        const hasPartialResult = data.status === 'failed' && data.outcome === 'partial';
        const partialConversationId = typeof data.conversation_id === 'string' ? data.conversation_id : null;
        finishRun();
        updatePendingPrompt(null);
        if (data.status === 'cancelled') {
          showToast({
            body: 'Task cancelled',
            uniqueID: 'magnitude-task-cancelled',
          });
        }
        if (failedPrompt) {
          setDraft((prev) => restoreDraftOnFailure(prev, failedPrompt));
        }
        if (hasPartialResult && mayUpdateSelection) {
          if (partialConversationId) {
            isNewChatDraftRef.current = false;
            selectionGate.invalidate();
            updateSelection(partialConversationId);
          }
          setTranscript((prev) => mergeCompletedTurn(prev, createPartialTurn(failedPrompt, data)));
          if (partialConversationId) await refreshSessions(true, false);
        }
        if (mayUpdateSelection && data.error === 'model_mismatch' && data.expected_model && selectedIdRef.current && failedPrompt) {
          setMismatchRetry({
            conversationId: selectedIdRef.current,
            message: failedPrompt,
            expectedModel: String(data.expected_model),
            projectMemoryQuery,
          });
        } else {
          setMismatchRetry(null);
        }
        setErrorText(data.detail || data.error || `Status: ${data.status}`);
      }
    },
    [beginRun, finishRun, refreshSessions, selectionGate, showToast, updatePendingPrompt, updateSelection],
  );

  schedulePollRef.current = (taskId: string, delayMs?: number) => {
    stopPolling();
    const pollIsCurrent = pollGate.capture();
    const runIsCurrent = runGate.capture();
    const isCurrent = () => pollIsCurrent() && runIsCurrent() && activeTaskRef.current === taskId;
    const waitMs = delayMs ?? computeNextPollDelayMs(0) ?? 2000;
    pollTimerRef.current = window.setTimeout(async () => {
      const app = appRef.current;
      if (!app || !isCurrent()) return;
      try {
        const res = await app.callServerTool({
          name: 'magnitude_task_status',
          arguments: { task_id: taskId, wait_seconds: 0 },
        });
        if (!isCurrent()) return;
        pollErrorsRef.current = 0;
        const data = extractResultPayload(res);
        if (data?.status === 'not_found') {
          await applyPayload({ ...data, status: 'failed', error: 'Task no longer exists.' });
        } else if (data && classifyToolPayloadOutcome(data) !== 'unknown') {
          await applyPayload(data);
        } else {
          schedulePollRef.current(taskId);
        }
      } catch (err) {
        if (!isCurrent()) return;
        const nextErrors = pollErrorsRef.current + 1;
        pollErrorsRef.current = nextErrors;
        const nextDelay = computeNextPollDelayMs(nextErrors);
        const message = err instanceof Error ? err.message : String(err);
        if (nextDelay !== null) {
          schedulePollRef.current(taskId, nextDelay);
        } else {
          const failedPrompt = pendingPromptRef.current;
          finishRun();
          updatePendingPrompt(null);
          setDraft((prev) => restoreDraftOnFailure(prev, failedPrompt));
          setErrorText(
            `Polling stopped after ${nextErrors} consecutive errors: ${message}`,
          );
        }
      }
    }, waitMs);
  };

  useEffect(() => {
    const app = new App({ name: 'Magnitude Chat', version: '0.4.1' }, {});
    appRef.current = app;
    const initialSelectionIsCurrent = selectionGate.capture();
    // Host notifications carry no request ID. Track the current host
    // invocation separately from requests started by the view.
    let hostRunIsCurrent = runGate.capture();
    let hostInputReceived = false;
    let hostFinished = false;

    app.ontoolinput = ({ arguments: args }: any) => {
      if (appRef.current !== app || sendingRef.current || activeTaskRef.current) return;
      if (!hostFinished && (hostInputReceived || !hostRunIsCurrent())) return;
      hostInputReceived = true;
      hostFinished = false;
      hostRunIsCurrent = runGate.capture();
      if (args && typeof args === 'object') {
        const prompt = args.prompt || args.message;
        if (typeof prompt === 'string' && prompt.trim()) {
          hostRunIsCurrent = beginRun();
          updatePendingPrompt(prompt);
          updateSending(true);
        }
      }
    };

    app.ontoolresult = (result: any) => {
      if (appRef.current !== app || hostFinished || !hostRunIsCurrent()) return;
      hostFinished = true;
      const payload = extractResultPayload(result);
      if (payload) {
        void applyPayload(payload, initialSelectionIsCurrent());
      }
    };

    app.ontoolcancelled = () => {
      if (appRef.current !== app || hostFinished || !hostInputReceived || !hostRunIsCurrent()) return;
      hostFinished = true;
      const cancelledPrompt = pendingPromptRef.current;
      finishRun();
      updatePendingPrompt(null);
      setDraft((prev) => restoreDraftOnFailure(prev, cancelledPrompt));
      showToast({
        body: 'Task cancelled',
        uniqueID: 'magnitude-task-cancelled',
      });
    };

    app.onhostcontextchanged = (ctx: any) => {
      if (ctx?.theme === 'light' || ctx?.theme === 'dark') {
        onColorModeChange(ctx.theme);
        applyDocumentTheme(ctx.theme);
      }
      if (ctx?.styles?.variables) {
        applyHostStyleVariables(ctx.styles.variables);
      }
    };

    let isDisposed = false;
    void (async () => {
      try {
        await app.connect();
        if (isDisposed) return;
        const ctx = app.getHostContext();
        if (ctx?.theme === 'light' || ctx?.theme === 'dark') {
          onColorModeChange(ctx.theme);
          applyDocumentTheme(ctx.theme);
        }
        if (ctx?.styles?.variables) {
          applyHostStyleVariables(ctx.styles.variables);
        }
        await refreshSessions(false);
      } catch (err) {
        if (isDisposed) return;
        setMagnitudeStatus('error');
        setErrorText(formatConnectError(err));
      }
    })();

    return () => {
      isDisposed = true;
      appRef.current = null;
      runGate.invalidate();
      cancelRequestRef.current = null;
      stopPolling();
    };
  }, [applyPayload, beginRun, finishRun, onColorModeChange, refreshSessions, runGate, selectionGate, showToast, stopPolling, updatePendingPrompt, updateSending]);

  // Visibility-aware 4s idle auto-sync so runs triggered from the main chat appear automatically.
  useEffect(() => {
    const id = window.setInterval(() => {
      triggerIdleSync(
        {
          visibilityState: document.visibilityState,
          runningTaskId,
          sending,
          switchingModel,
        },
        refreshSessions,
      );
    }, 4000);
    return () => window.clearInterval(id);
  }, [refreshSessions, runningTaskId, sending, switchingModel]);

  const handleLoadModel = useCallback(
    async (modelId: string) => {
      const app = appRef.current;
      if (!app || switchingModel || runningTaskId) return;
      setSwitchingModel(true);
      setErrorText(null);
      try {
        const res = await app.callServerTool({
          name: 'magnitude_load_model',
          arguments: { model_id: modelId },
        });
        const data = extractResultPayload(res);
        if (data?.status === 'loaded') {
          showToast({
            body: `Loaded ${shortModel(data.model || modelId)}`,
            uniqueID: 'magnitude-model-loaded',
          });
          await refreshSessions(true);
        } else if (data) {
          setErrorText(data.detail || data.error || `Status: ${data.status}`);
        }
      } catch (err) {
        setErrorText(`Model load failed: ${err instanceof Error ? err.message : String(err)}`);
      } finally {
        setSwitchingModel(false);
      }
    },
    [refreshSessions, runningTaskId, showToast, switchingModel],
  );

  const handleDeleteSession = useCallback(async () => {
    const app = appRef.current;
    if (!app || !selectedConversationId || runningTaskId) return;
    const selectionIsCurrent = selectionGate.capture();
    setMismatchRetry(null);
    try {
      const res = await app.callServerTool({
        name: 'magnitude_ui_delete_session',
        arguments: { conversation_id: selectedConversationId },
      });
      const data = extractResultPayload(res);
      if (data?.status === 'deleted') {
        const resetSelection = selectionIsCurrent();
        if (resetSelection) {
          selectionGate.invalidate();
          isNewChatDraftRef.current = false;
          updateSelection(null);
        }
        showToast({
          body: 'Session deleted',
          uniqueID: 'magnitude-session-deleted',
        });
        await refreshSessions(!resetSelection);
      } else if (data && selectionIsCurrent()) {
        setErrorText(data.detail || data.error || 'Delete failed');
      }
    } catch (err) {
      if (!selectionIsCurrent()) return;
      setErrorText(`Delete failed: ${err instanceof Error ? err.message : String(err)}`);
    }
  }, [refreshSessions, runningTaskId, selectedConversationId, selectionGate, showToast, updateSelection]);

  const handleImportSession = useCallback(async (content: string) => {
    const app = appRef.current;
    if (!app) throw new Error('The chat is disconnected.');
    const result = extractResultPayload(await app.callServerTool({
      name: 'magnitude_import_conversation', arguments: { content },
    }));
    if (result?.status !== 'ok' || typeof result.conversation_id !== 'string') {
      throw new Error(result?.detail || 'The server did not confirm the import.');
    }
    await handleSelectSession(result.conversation_id);
    await refreshSessions(true, false);
  }, [handleSelectSession, refreshSessions]);

  const deliverExport = async (
    app: NonNullable<typeof appRef.current>,
    result: Record<string, any> | null,
  ): Promise<ConversationExportResult> => {
    if (!result || result.status !== 'ok' || typeof result.content !== 'string'
        || typeof result.filename !== 'string' || typeof result.mime_type !== 'string') {
      throw new Error(result?.detail || 'The server did not return an export.');
    }
    if (!app.getHostCapabilities()?.downloadFile) {
      setExportPreview({ filename: result.filename, content: result.content });
      return 'success';
    }
    const outcome = await app.downloadFile({ contents: [{
      type: 'resource',
      resource: {
        uri: 'file:///' + encodeURIComponent(result.filename),
        mimeType: result.mime_type,
        text: result.content,
      },
    }] });
    if (classifyDownloadFileOutcome(outcome) === 'failed') {
      setErrorText('The host could not complete the download (declined, cancelled, or failed).');
      return 'failed';
    }
    return 'success';
  };

  const handleExportSession = useCallback(async (format: 'json' | 'markdown') => {
    const app = appRef.current;
    if (!app || !selectedIdRef.current || exportingSession || activeTaskRef.current || sendingRef.current) return;
    setExportingSession(true);
    setErrorText(null);
    try {
      const result = extractResultPayload(await app.callServerTool({
        name: 'magnitude_export_conversation', arguments: { conversation_id: selectedIdRef.current, format },
      }));
      await deliverExport(app, result);
    } catch (reason) {
      setErrorText(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setExportingSession(false);
    }
  }, [exportingSession]);

  const handleExportConversations = useCallback(async (conversationIds: string[]): Promise<ConversationExportResult> => {
    const app = appRef.current;
    const selectedIds = [...conversationIds];
    if (!app || selectedIds.length < 1 || selectedIds.length > 100 || exportingSession
        || activeTaskRef.current || sendingRef.current) return 'failed';
    setExportingSession(true);
    setErrorText(null);
    try {
      const result = extractResultPayload(await app.callServerTool({
        name: 'magnitude_export_conversations', arguments: { conversation_ids: selectedIds },
      }));
      return await deliverExport(app, result);
    } catch (reason) {
      setErrorText(reason instanceof Error ? reason.message : String(reason));
      return 'failed';
    } finally {
      setExportingSession(false);
    }
  }, [exportingSession]);

  const handleNewChat = useCallback(() => {
    if (activeTaskRef.current || sendingRef.current) return;
    selectionGate.invalidate();
    isNewChatDraftRef.current = true;
    setNewChatWorkspace('');
    setNewChatSmartRouting(false);
    setMemoryDraft(null);
    updateSelection(null);
    setErrorText(null);
    setMismatchRetry(null);
  }, [selectionGate, updateSelection]);

  const handleSendMessage = useCallback(
    async (value: string, opts?: { autoLoad?: boolean; conversationId?: string | null; projectMemoryQuery?: string }) => {
      const app = appRef.current;
      const message = value.trim();
      if (!app || !message || sendingRef.current || activeTaskRef.current || switchingModel) return;

      const targetConvId = opts?.conversationId !== undefined ? opts.conversationId : selectedIdRef.current;
      const workspace = targetConvId ? undefined : newChatWorkspace.trim();
      let projectMemoryQuery = opts?.projectMemoryQuery;
      if (!opts?.autoLoad && memoryDraft?.conversationId === targetConvId) {
        projectMemoryQuery = memoryDraft.query.trim();
      }
      if (!targetConvId && !workspace) projectMemoryQuery = undefined;
      setMemoryDraft(null);
      const runIsCurrent = beginRun();
      setDraft('');
      updateSending(true);
      updatePendingPrompt(message);
      setErrorText(null);
      setMismatchRetry(null);

      try {
        const res = targetConvId
          ? await app.callServerTool({
              name: 'magnitude_send_message',
              arguments: {
                conversation_id: targetConvId,
                message,
                auto_load: Boolean(opts?.autoLoad),
                ...(projectMemoryQuery ? { project_memory_query: projectMemoryQuery } : {}),
                wait_seconds: 30,
              },
            })
          : await app.callServerTool({
              name: 'magnitude_invoke_subagent',
              arguments: {
                prompt: message,
                mode: 'chat',
                ...(workspace ? { workspace, skills: [] } : {}),
                ...(projectMemoryQuery ? { project_memory_query: projectMemoryQuery } : {}),
                profile: 'lightweight',
                ...(newChatPersonaId ? { persona_id: newChatPersonaId } : {}),
                ...newChatDelegationArgs(newChatDelegation),
                ...(newChatSmartRouting ? { smart_routing: true } : {}),
                wait_seconds: 30,
              },
            });
        if (!runIsCurrent()) return;
        const data = extractResultPayload(res);
        if (classifyToolPayloadOutcome(data) === 'unknown') {
          finishRun();
          updatePendingPrompt(null);
          setDraft((prev) => restoreDraftOnFailure(prev, message));
          setErrorText(
            data?.detail ||
              data?.error ||
              (typeof data?.text === 'string' && data.text.trim()
                ? data.text
                : 'Unexpected response from Magnitude subagent.'),
          );
        } else if (data) {
          await applyPayload(data, true, projectMemoryQuery);
        }
      } catch (err) {
        if (!runIsCurrent()) return;
        finishRun();
        updatePendingPrompt(null);
        setDraft((prev) => restoreDraftOnFailure(prev, message));
        setErrorText(`Send failed: ${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [applyPayload, beginRun, finishRun, memoryDraft, newChatDelegation, newChatPersonaId, newChatSmartRouting, newChatWorkspace, switchingModel, updatePendingPrompt, updateSending],
  );

  const handleRetryMismatch = useCallback(async () => {
    if (!mismatchRetry || retryingMismatch || sending || switchingModel) return;
    const retryTarget = mismatchRetry;
    setRetryingMismatch(true);
    try {
      await handleSendMessage(retryTarget.message, {
        autoLoad: true,
        conversationId: retryTarget.conversationId,
        projectMemoryQuery: retryTarget.projectMemoryQuery,
      });
    } finally {
      setRetryingMismatch(false);
    }
  }, [handleSendMessage, mismatchRetry, retryingMismatch, sending, switchingModel]);

  const handleCancelTask = useCallback(async () => {
    const app = appRef.current;
    const taskId = activeTaskRef.current;
    if (!app || !taskId || cancelRequestRef.current) return;
    const runIsCurrent = runGate.capture();
    const isCurrent = () => runIsCurrent() && activeTaskRef.current === taskId;
    const request = {};
    cancelRequestRef.current = request;
    setCancelling(true);
    try {
      const res = await app.callServerTool({
        name: 'magnitude_cancel_task',
        arguments: { task_id: taskId },
      });
      if (!isCurrent()) return;
      const data = extractResultPayload(res);
      if (data && isTerminalCancellationResult(data)) {
        await applyPayload(data);
      } else {
        setErrorText(`Cancel failed: ${data?.detail || data?.error || data?.status || 'Unexpected response.'}`);
      }
    } catch (err) {
      if (!isCurrent()) return;
      setErrorText(`Cancel failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      if (cancelRequestRef.current === request) {
        cancelRequestRef.current = null;
        setCancelling(false);
      }
    }
  }, [applyPayload, runGate]);

  const metaMode = selectedMeta?.mode ? String(selectedMeta.mode) : '';
  const isArchive = metaMode === 'archive'
    || sessions.some(session => session.conversation_id === selectedConversationId && session.mode === 'archive');
  const metaWorkspace = selectedMeta?.workspace ? String(selectedMeta.workspace) : '';

  const isBusy = Boolean(runningTaskId) || sending || switchingModel;
  const composerStatus = deriveComposerStatus({
    magnitudeStatus,
    switchingModel,
    errorText,
  });

  return (
    <AppShell height="fill" contentPadding={0}>
      <Layout
          height="fill"
          defaultHasDividers
          header={
            <ChatHeader
              magnitudeStatus={magnitudeStatus}
              activeModel={activeModel}
              installedModels={installedModels}
              switchingModel={switchingModel}
              isBusy={isBusy}
              sessions={sessions}
              selectedConversationId={selectedConversationId}
              metaMode={metaMode}
              metaWorkspace={metaWorkspace}
              newChatDelegation={newChatDelegation}
              personas={personas}
              personaError={personaError}
              onMutatePersona={mutatePersona}
              newChatPersonaId={newChatPersonaId}
              onChangeNewChatPersona={setNewChatPersonaId}
              onChangeNewChatDelegation={setNewChatDelegation}
              sessionDelegation={sessionDelegationLabel(selectedMeta)}
              onSelectModel={handleLoadModel}
              onSelectSession={handleSelectSession}
              onNewChat={handleNewChat}
              onDeleteSession={handleDeleteSession}
              onImportSession={() => setImportOpen(true)}
              onExportSession={handleExportSession}
              onExportConversations={handleExportConversations}
              exportingSession={exportingSession}
              onRefreshSessions={() => refreshSessions(true)}
              activePanel={activePanel}
              onSelectPanel={setActivePanel}
            />
          }
          content={
            <LayoutContent padding={0} isScrollable={false}>
              <VStack gap={0} height="100%" width="100%">
                {runningTaskId && (
                  <LiveRunBanner
                    model={runningModel}
                    activeModel={activeModel}
                    elapsedSeconds={runningElapsed}
                    progress={runningProgress}
                    isCancelling={cancelling}
                    onCancel={handleCancelTask}
                  />
                )}

                {errorText && (
                  <Banner
                    status="error"
                    container="section"
                    title="Magnitude Subagent"
                    description={errorText}
                    isDismissable
                    dismissLabel="Dismiss error"
                    onDismiss={() => {
                      setErrorText(null);
                      setMismatchRetry(null);
                    }}
                    endContent={
                      mismatchRetry ? (
                        <Button
                          label={`Load ${shortModel(mismatchRetry.expectedModel)} & Retry`}
                          variant="secondary"
                          size="sm"
                          isLoading={retryingMismatch || sending}
                          isDisabled={retryingMismatch || sending || switchingModel}
                          onClick={() => void handleRetryMismatch()}
                        />
                      ) : undefined
                    }
                  />
                )}

                {activePanel === 'models' ? (
                  <StackItem size="fill" isScrollable>
                    <ModelCatalogPanel models={installedModels} status={magnitudeStatus}
                      activeModel={activeModel} busy={isBusy} onRefresh={() => refreshSessions(true, false)}
                      onLoad={handleLoadModel} />
                  </StackItem>
                ) : activePanel === 'memory' ? (
                  <StackItem size="fill" isScrollable>
                    <ProjectMemoryPanel
                      key={metaWorkspace}
                      initialWorkspace={metaWorkspace}
                      selectedConversationId={selectedConversationId}
                      call={callProjectMemory}
                    />
                  </StackItem>
                ) : activePanel === 'workspace' ? (
                  <StackItem size="fill" isScrollable>
                    <WorkspacePanel
                      initialWorkspace={metaWorkspace || newChatWorkspace.trim()}
                      selectedConversationId={selectedConversationId}
                      personas={personas}
                      isBusy={isBusy}
                      callTool={callWorkspaceTool}
                      onTrackAsyncRun={async (prompt, payload) => {
                        beginRun();
                        updatePendingPrompt(prompt);
                        updateSending(true);
                        setActivePanel('chat');
                        await applyPayload(payload, true);
                      }}
                      onRefreshSessions={() => refreshSessions(true, false)}
                    />
                  </StackItem>
                ) : activePanel === 'integrations' ? (
                  <StackItem size="fill" isScrollable>
                    <IntegrationsPanel load={loadIntegrations} />
                  </StackItem>
                ) : (
                <StackItem size="fill" isScrollable ref={chatScrollRef}>
                  <ChatLayout
                    density="compact"
                    scrollRef={chatScrollRef}
                    composer={isArchive ? (
                      <VStack padding={2}><Text size="sm" color="secondary">Archived conversation · read-only</Text></VStack>
                    ) : (
                      <VStack gap={1}>
                        {!selectedConversationId && (
                          <VStack padding={2} gap={2}>
                            <TextInput label="Workspace path" size="sm" isOptional value={newChatWorkspace}
                              isDisabled={isBusy} onChange={value => {
                                setNewChatWorkspace(value);
                                setMemoryDraft(null);
                              }} />
                            <Switch
                              label="Smart routing"
                              labelTooltip="Run optional Codemode capability routing before starting this chat"
                              size="sm"
                              value={newChatSmartRouting}
                              isDisabled={isBusy}
                              onChange={setNewChatSmartRouting}
                            />
                          </VStack>
                        )}
                        {(selectedConversationId ? metaWorkspace : newChatWorkspace.trim()) && (
                          <VStack padding={2}>
                            <TextInput label="Search project memory for the next message" size="sm"
                              value={memoryDraft?.conversationId === selectedConversationId ? memoryDraft.query : ''}
                              isDisabled={isBusy}
                              onChange={query => setMemoryDraft({ conversationId: selectedConversationId, query })} />
                          </VStack>
                        )}
                        <ChatComposer
                          density="compact"
                          value={draft}
                          onChange={setDraft}
                          onSubmit={(val) => void handleSendMessage(val)}
                          onStop={() => void handleCancelTask()}
                          isStopShown={Boolean(runningTaskId)}
                          isDisabled={(sending && !runningTaskId) || switchingModel}
                          status={composerStatus}
                          statusPosition="top"
                          placeholder={
                            selectedConversationId
                              ? 'Send a follow-up to the Magnitude subagent...'
                              : 'Start a new local Magnitude chat...'
                          }
                        />
                      </VStack>
                    )}
                  >
                    <ChatTranscript
                      selectedConversationId={selectedConversationId}
                      transcript={transcript}
                      sending={sending}
                      pendingPrompt={pendingPrompt}
                      isBusy={isBusy}
                    />
                  </ChatLayout>
                </StackItem>
                )}
              </VStack>
            </LayoutContent>
          }
      />
      {importOpen && (
        <TranscriptImportDialog onImport={handleImportSession} onClose={() => setImportOpen(false)} />
      )}
      {exportPreview && (
        <Dialog isOpen onOpenChange={open => { if (!open) setExportPreview(null); }}>
          <VStack gap={2}>
            <TextArea label={exportPreview.filename} value={exportPreview.content} isReadOnly rows={12} />
            <Button label="Close" onClick={() => setExportPreview(null)} />
          </VStack>
        </Dialog>
      )}
    </AppShell>
  );
}
