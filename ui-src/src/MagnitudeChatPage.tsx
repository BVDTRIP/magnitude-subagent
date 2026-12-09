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
import { Button } from '@astryxdesign/core/Button';
import { useToast } from '@astryxdesign/core/Toast';

import { themes, defaultThemeSlug } from './astryx-themes';
import { ChatHeader } from './components/ChatHeader';
import { ChatTranscript } from './components/ChatTranscript';
import { LiveRunBanner } from './components/LiveRunBanner';
import {
  classifyToolPayloadOutcome,
  computeNextPollDelayMs,
  deriveComposerStatus,
  extractResultPayload,
  formatConnectError,
  mergeCompletedTurn,
  resolveInitialColorMode,
  resolveTargetSessionId,
  restoreDraftOnFailure,
  shortModel,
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

  const selectedIdRef = useRef<string | null>(null);
  selectedIdRef.current = selectedConversationId;
  const isNewChatDraftRef = useRef<boolean>(false);
  const pendingPromptRef = useRef<string | null>(null);
  pendingPromptRef.current = pendingPrompt;
  const sendingRef = useRef<boolean>(false);
  sendingRef.current = sending;

  const stopPolling = useCallback(() => {
    if (pollTimerRef.current !== null) {
      window.clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  }, []);

  const loadSession = useCallback(async (conversationId: string) => {
    const app = appRef.current;
    if (!app) return;
    try {
      const res = await app.callServerTool({
        name: 'magnitude_ui_get_session',
        arguments: { conversation_id: conversationId },
      });
      const data = extractResultPayload(res);
      if (data?.status === 'ok') {
        isNewChatDraftRef.current = false;
        setSelectedConversationId(conversationId);
        setSelectedMeta(data.meta || null);
        setTranscript(Array.isArray(data.transcript) ? data.transcript : []);
        setErrorText(null);
      }
    } catch (err) {
      setErrorText(`Failed to load transcript: ${err instanceof Error ? err.message : String(err)}`);
    }
  }, []);

  const schedulePollRef = useRef<(taskId: string, delayMs?: number) => void>(() => {});

  const refreshSessions = useCallback(
    async (keepSelected = true) => {
      const app = appRef.current;
      if (!app) return;
      try {
        const res = await app.callServerTool({
          name: 'magnitude_ui_list_sessions',
          arguments: {},
        });
        const data = extractResultPayload(res);
        if (!data) return;

        if (data.magnitude?.status === 'ok') {
          setMagnitudeStatus('ok');
          setActiveModel(data.magnitude.default_model || '');
          if (Array.isArray(data.magnitude.installed_models)) {
            setInstalledModels(data.magnitude.installed_models);
          }
        } else if (data.magnitude?.error) {
          setMagnitudeStatus('error');
          setErrorText(data.magnitude.detail || data.magnitude.error);
        }

        const nextSessions: SessionSummary[] = Array.isArray(data.sessions) ? data.sessions : [];
        setSessions(nextSessions);

        if (data.busy?.active_task_id && !String(data.busy.active_task_id).startsWith('res-')) {
          setRunningTaskId(data.busy.active_task_id);
          setRunningModel(data.busy.active_model || data.magnitude?.default_model || '');
          schedulePollRef.current(data.busy.active_task_id);
        } else if (!sendingRef.current) {
          setRunningTaskId(null);
          setRunningProgress(null);
          stopPolling();
        }

        const targetId = resolveTargetSessionId({
          keepSelected,
          isNewChatDraft: isNewChatDraftRef.current,
          currentSelectedId: selectedIdRef.current,
          sessions: nextSessions,
        });
        setSelectedConversationId(targetId);
        if (targetId) {
          await loadSession(targetId);
        }
      } catch (err) {
        setErrorText(`Failed to load sessions: ${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [loadSession, stopPolling],
  );

  const applyPayload = useCallback(
    async (data: Record<string, any>) => {
      setErrorText(null);
      const outcome = classifyToolPayloadOutcome(data);

      if (data.conversation_id) {
        isNewChatDraftRef.current = false;
      }

      if (outcome === 'view') {
        if (data.magnitude?.status === 'ok') {
          setMagnitudeStatus('ok');
          setActiveModel(data.magnitude.default_model || '');
          if (Array.isArray(data.magnitude.installed_models)) {
            setInstalledModels(data.magnitude.installed_models);
          }
        } else if (data.magnitude?.error) {
          setMagnitudeStatus('error');
          setErrorText(data.magnitude.detail || data.magnitude.error);
        }
        setSessions(Array.isArray(data.sessions) ? data.sessions : []);
        if (data.selected_conversation_id) {
          isNewChatDraftRef.current = false;
        }
        setSelectedConversationId(data.selected_conversation_id || null);
        setSelectedMeta(data.selected_meta || null);
        setTranscript(Array.isArray(data.transcript) ? data.transcript : []);
        if (data.busy?.active_task_id && !String(data.busy.active_task_id).startsWith('res-')) {
          setRunningTaskId(data.busy.active_task_id);
          setRunningModel(data.busy.active_model || data.magnitude?.default_model || '');
          schedulePollRef.current(data.busy.active_task_id);
        }
        return;
      }

      if (outcome === 'running') {
        const tid = data.task_id || null;
        setMismatchRetry(null);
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
        pollErrorsRef.current = 0;
        setRunningTaskId(null);
        setRunningProgress(null);
        setSending(false);
        setMismatchRetry(null);
        stopPolling();
        if (data.model) {
          setMagnitudeStatus('ok');
          setActiveModel(data.model);
        }
        const convId = data.conversation_id;
        if (convId) {
          isNewChatDraftRef.current = false;
          setSelectedConversationId(convId);
          const syntheticTurn: Turn = {
            prompt: pendingPromptRef.current || '(delegated prompt)',
            text: data.text || '',
            tool_calls: Array.isArray(data.tool_calls) ? data.tool_calls : [],
            model: data.model,
            sandbox_active: data.sandbox_active,
            elapsed_seconds: data.elapsed_seconds,
          };
          setTranscript((prev) => mergeCompletedTurn(prev, syntheticTurn));
          setPendingPrompt(null);
          await refreshSessions(true);
        }
        return;
      }

      if (outcome === 'error') {
        const failedPrompt = pendingPromptRef.current;
        pollErrorsRef.current = 0;
        setRunningTaskId(null);
        setRunningProgress(null);
        setSending(false);
        setPendingPrompt(null);
        pendingPromptRef.current = null;
        stopPolling();
        if (data.status === 'cancelled') {
          showToast({
            body: 'Task cancelled',
            uniqueID: 'magnitude-task-cancelled',
          });
        }
        if (failedPrompt) {
          setDraft((prev) => restoreDraftOnFailure(prev, failedPrompt));
        }
        if (data.error === 'model_mismatch' && data.expected_model && selectedIdRef.current && failedPrompt) {
          setMismatchRetry({
            conversationId: selectedIdRef.current,
            message: failedPrompt,
            expectedModel: String(data.expected_model),
          });
        } else {
          setMismatchRetry(null);
        }
        setErrorText(data.detail || data.error || `Status: ${data.status}`);
      }
    },
    [refreshSessions, showToast, stopPolling],
  );

  schedulePollRef.current = (taskId: string, delayMs?: number) => {
    stopPolling();
    const waitMs = delayMs ?? computeNextPollDelayMs(0) ?? 2000;
    pollTimerRef.current = window.setTimeout(async () => {
      const app = appRef.current;
      if (!app) return;
      try {
        const res = await app.callServerTool({
          name: 'magnitude_task_status',
          arguments: { task_id: taskId, wait_seconds: 0 },
        });
        pollErrorsRef.current = 0;
        const data = extractResultPayload(res);
        if (data) {
          await applyPayload(data);
        } else {
          schedulePollRef.current(taskId);
        }
      } catch (err) {
        const nextErrors = pollErrorsRef.current + 1;
        pollErrorsRef.current = nextErrors;
        const nextDelay = computeNextPollDelayMs(nextErrors);
        const message = err instanceof Error ? err.message : String(err);
        if (nextDelay !== null) {
          schedulePollRef.current(taskId, nextDelay);
        } else {
          pollErrorsRef.current = 0;
          stopPolling();
          setRunningTaskId(null);
          setRunningProgress(null);
          setSending(false);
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

    app.ontoolinput = ({ arguments: args }: any) => {
      if (args && typeof args === 'object') {
        const prompt = args.prompt || args.message;
        if (typeof prompt === 'string' && prompt.trim()) {
          setPendingPrompt(prompt);
          setSending(true);
        }
      }
    };

    app.ontoolresult = (result: any) => {
      const payload = extractResultPayload(result);
      if (payload) {
        void applyPayload(payload);
      }
    };

    app.ontoolcancelled = () => {
      pollErrorsRef.current = 0;
      setSending(false);
      setRunningTaskId(null);
      setRunningProgress(null);
      stopPolling();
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
      stopPolling();
    };
  }, [applyPayload, onColorModeChange, refreshSessions, showToast, stopPolling]);

  // Visibility-aware 4s idle auto-sync so runs triggered from the main chat appear automatically.
  useEffect(() => {
    const id = window.setInterval(() => {
      if (document.visibilityState === 'visible' && !runningTaskId && !sending && !switchingModel) {
        void refreshSessions(true);
      }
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
    isNewChatDraftRef.current = false;
    setMismatchRetry(null);
    try {
      const res = await app.callServerTool({
        name: 'magnitude_ui_delete_session',
        arguments: { conversation_id: selectedConversationId },
      });
      const data = extractResultPayload(res);
      if (data?.status === 'deleted') {
        setSelectedConversationId(null);
        setSelectedMeta(null);
        setTranscript([]);
        showToast({
          body: 'Session deleted',
          uniqueID: 'magnitude-session-deleted',
        });
        await refreshSessions(false);
      } else if (data) {
        setErrorText(data.detail || data.error || 'Delete failed');
      }
    } catch (err) {
      setErrorText(`Delete failed: ${err instanceof Error ? err.message : String(err)}`);
    }
  }, [refreshSessions, runningTaskId, selectedConversationId, showToast]);

  const handleNewChat = useCallback(() => {
    if (runningTaskId || sending) return;
    isNewChatDraftRef.current = true;
    setSelectedConversationId(null);
    setSelectedMeta(null);
    setTranscript([]);
    setErrorText(null);
    setMismatchRetry(null);
  }, [runningTaskId, sending]);

  const handleSendMessage = useCallback(
    async (value: string, opts?: { autoLoad?: boolean; conversationId?: string | null }) => {
      const app = appRef.current;
      const message = value.trim();
      if (!app || !message || sending || switchingModel) return;

      const targetConvId = opts?.conversationId !== undefined ? opts.conversationId : selectedConversationId;
      setDraft('');
      setSending(true);
      setPendingPrompt(message);
      pendingPromptRef.current = message;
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
                wait_seconds: 30,
              },
            })
          : await app.callServerTool({
              name: 'magnitude_invoke_subagent',
              arguments: {
                prompt: message,
                mode: 'chat',
                profile: 'lightweight',
                wait_seconds: 30,
              },
            });
        const data = extractResultPayload(res);
        if (classifyToolPayloadOutcome(data) === 'unknown') {
          setSending(false);
          setPendingPrompt(null);
          pendingPromptRef.current = null;
          setDraft((prev) => restoreDraftOnFailure(prev, message));
          setErrorText(
            data?.detail ||
              data?.error ||
              (typeof data?.text === 'string' && data.text.trim()
                ? data.text
                : 'Unexpected response from Magnitude subagent.'),
          );
        } else if (data) {
          await applyPayload(data);
        }
      } catch (err) {
        setSending(false);
        setPendingPrompt(null);
        pendingPromptRef.current = null;
        setDraft((prev) => restoreDraftOnFailure(prev, message));
        setErrorText(`Send failed: ${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [applyPayload, selectedConversationId, sending, switchingModel],
  );

  const handleRetryMismatch = useCallback(async () => {
    if (!mismatchRetry || retryingMismatch || sending || switchingModel) return;
    const retryTarget = mismatchRetry;
    setRetryingMismatch(true);
    try {
      await handleSendMessage(retryTarget.message, {
        autoLoad: true,
        conversationId: retryTarget.conversationId,
      });
    } finally {
      setRetryingMismatch(false);
    }
  }, [handleSendMessage, mismatchRetry, retryingMismatch, sending, switchingModel]);

  const handleCancelTask = useCallback(async () => {
    const app = appRef.current;
    if (!app || !runningTaskId || cancelling) return;
    setCancelling(true);
    setPendingPrompt(null);
    pendingPromptRef.current = null;
    setMismatchRetry(null);
    try {
      const res = await app.callServerTool({
        name: 'magnitude_cancel_task',
        arguments: { task_id: runningTaskId },
      });
      const data = extractResultPayload(res);
      if (data) {
        await applyPayload(data);
      }
    } catch (err) {
      setErrorText(`Cancel failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setCancelling(false);
    }
  }, [applyPayload, cancelling, runningTaskId]);

  const metaMode = selectedMeta?.mode ? String(selectedMeta.mode) : '';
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
              onSelectModel={handleLoadModel}
              onSelectSession={loadSession}
              onNewChat={handleNewChat}
              onDeleteSession={handleDeleteSession}
              onRefreshSessions={() => refreshSessions(true)}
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

                <StackItem size="fill" isScrollable ref={chatScrollRef}>
                  <ChatLayout
                    density="compact"
                    scrollRef={chatScrollRef}
                    composer={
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
                    }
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
              </VStack>
            </LayoutContent>
          }
      />
    </AppShell>
  );
}
