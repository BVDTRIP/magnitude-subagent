import { useCallback, useEffect, useRef, useState } from 'react';
import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from '@modelcontextprotocol/ext-apps';

import { Theme } from '@astryxdesign/core/theme';
import { AppShell } from '@astryxdesign/core/AppShell';
import {
  HStack,
  Layout,
  LayoutContent,
  LayoutHeader,
  StackItem,
  VStack,
} from '@astryxdesign/core/Layout';
import { Heading, Text } from '@astryxdesign/core/Text';
import {
  ChatComposer,
  ChatLayout,
  ChatMessage,
  ChatMessageBubble,
  ChatMessageList,
  ChatMessageMetadata,
  ChatToolCalls,
  type ChatToolCallItem,
} from '@astryxdesign/core/Chat';
import { Badge } from '@astryxdesign/core/Badge';
import { Banner } from '@astryxdesign/core/Banner';
import { Button } from '@astryxdesign/core/Button';
import { CodeBlock } from '@astryxdesign/core/CodeBlock';
import { DropdownMenu } from '@astryxdesign/core/DropdownMenu';
import { EmptyState } from '@astryxdesign/core/EmptyState';
import { Icon } from '@astryxdesign/core/Icon';
import { Markdown } from '@astryxdesign/core/Markdown';
import { Spinner } from '@astryxdesign/core/Spinner';

import {
  ArrowPathIcon,
  CpuChipIcon,
  ChatBubbleLeftRightIcon,
  FolderIcon,
  PlusIcon,
  TrashIcon,
} from '@heroicons/react/24/outline';

import { themes, defaultThemeSlug } from './astryx-themes';
import {
  classifyToolPayloadOutcome,
  extractResultPayload,
  mergeCompletedTurn,
  resolveTargetSessionId,
  shortModel,
  summarizeArgsTarget,
  type InstalledModel,
  type LiveProgress,
  type MismatchRetryState,
  type SessionSummary,
  type ToolCallItem,
  type Turn,
} from './chatState';

function toAstryxToolCalls(
  calls: ToolCallItem[],
  defaultStatus: 'complete' | 'running' = 'complete',
): ChatToolCallItem[] {
  return calls.map((tc): ChatToolCallItem => ({
    name: tc.name,
    target: summarizeArgsTarget(tc.args),
    status: tc.status === 'error' ? 'error' : defaultStatus,
    resultDetail:
      tc.args && Object.keys(tc.args).length > 0 ? (
        <CodeBlock
          code={JSON.stringify(tc.args, null, 2)}
          language="json"
          maxHeight="30vh"
        />
      ) : undefined,
  }));
}

export default function MagnitudeChatPage() {
  const appRef = useRef<App | null>(null);
  const pollTimerRef = useRef<number | null>(null);
  const chatScrollRef = useRef<HTMLElement | null>(null);

  const [colorMode, setColorMode] = useState<'light' | 'dark' | 'system'>('system');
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
  const [errorText, setErrorText] = useState<string | null>(null);
  const [mismatchRetry, setMismatchRetry] = useState<MismatchRetryState | null>(null);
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

  const schedulePollRef = useRef<(taskId: string) => void>(() => {});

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
        setRunningTaskId(null);
        setRunningProgress(null);
        setSending(false);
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
        setRunningTaskId(null);
        setRunningProgress(null);
        setSending(false);
        stopPolling();
        if (data.error === 'model_mismatch' && data.expected_model && selectedIdRef.current && pendingPromptRef.current) {
          setMismatchRetry({
            conversationId: selectedIdRef.current,
            message: pendingPromptRef.current,
            expectedModel: String(data.expected_model),
          });
        } else {
          setMismatchRetry(null);
        }
        setErrorText(data.detail || data.error || `Status: ${data.status}`);
      }
    },
    [refreshSessions, stopPolling],
  );

  schedulePollRef.current = (taskId: string) => {
    stopPolling();
    pollTimerRef.current = window.setTimeout(async () => {
      const app = appRef.current;
      if (!app) return;
      try {
        const res = await app.callServerTool({
          name: 'magnitude_task_status',
          arguments: { task_id: taskId, wait_seconds: 0 },
        });
        const data = extractResultPayload(res);
        if (data) {
          await applyPayload(data);
        }
      } catch (err) {
        setErrorText(`Poll error: ${err instanceof Error ? err.message : String(err)}`);
      }
    }, 2000);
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
      setSending(false);
      setRunningTaskId(null);
      setRunningProgress(null);
      stopPolling();
    };

    app.onhostcontextchanged = (ctx: any) => {
      if (ctx?.theme === 'light' || ctx?.theme === 'dark') {
        setColorMode(ctx.theme);
        applyDocumentTheme(ctx.theme);
      }
      if (ctx?.styles?.variables) {
        applyHostStyleVariables(ctx.styles.variables);
      }
    };

    void (async () => {
      await app.connect();
      const ctx = app.getHostContext();
      if (ctx?.theme === 'light' || ctx?.theme === 'dark') {
        setColorMode(ctx.theme);
        applyDocumentTheme(ctx.theme);
      }
      if (ctx?.styles?.variables) {
        applyHostStyleVariables(ctx.styles.variables);
      }
      await refreshSessions(false);
    })();

    return () => {
      stopPolling();
    };
  }, [applyPayload, refreshSessions, stopPolling]);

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
    [refreshSessions, runningTaskId, switchingModel],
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
        await refreshSessions(false);
      } else if (data) {
        setErrorText(data.detail || data.error || 'Delete failed');
      }
    } catch (err) {
      setErrorText(`Delete failed: ${err instanceof Error ? err.message : String(err)}`);
    }
  }, [refreshSessions, runningTaskId, selectedConversationId]);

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
      if (!app || !message || sending) return;

      const targetConvId = opts?.conversationId !== undefined ? opts.conversationId : selectedConversationId;
      setDraft('');
      setSending(true);
      setPendingPrompt(message);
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
        setErrorText(`Send failed: ${err instanceof Error ? err.message : String(err)}`);
      }
    },
    [applyPayload, selectedConversationId, sending],
  );

  const handleCancelTask = useCallback(async () => {
    const app = appRef.current;
    if (!app || !runningTaskId) return;
    setPendingPrompt(null);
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
    }
  }, [applyPayload, runningTaskId]);

  const statusBadgeVariant =
    magnitudeStatus === 'ok' ? 'success' : magnitudeStatus === 'error' ? 'error' : 'neutral';

  const currentSession = sessions.find((s) => s.conversation_id === selectedConversationId);
  const sessionMenuLabel = currentSession
    ? `${currentSession.mode || 'chat'} · ${currentSession.turn_count ?? 0}t · ${(currentSession.last_prompt || currentSession.conversation_id).slice(0, 28)}`
    : sessions.length
      ? 'Select session'
      : 'No sessions';

  const sessionMenuItems = sessions.map((s) => ({
    label: `${s.mode || 'chat'} · ${s.turn_count ?? 0}t · ${(s.last_prompt || s.conversation_id).slice(0, 42)}`,
    onClick: () => {
      void loadSession(s.conversation_id);
    },
  }));

  const metaMode = selectedMeta?.mode ? String(selectedMeta.mode) : '';
  const metaWorkspace = selectedMeta?.workspace ? String(selectedMeta.workspace) : '';
  const liveTools = Array.isArray(runningProgress?.tool_calls) ? runningProgress!.tool_calls! : [];
  const livePreview = runningProgress?.text_preview || runningProgress?.thought_preview || '';
  const liveDescription = [
    shortModel(runningModel || activeModel),
    `${runningElapsed.toFixed(1)}s`,
    typeof runningProgress?.last_activity_seconds_ago === 'number'
      ? `last event ${runningProgress.last_activity_seconds_ago}s ago`
      : '',
  ]
    .filter(Boolean)
    .join(' · ');

  const modelMenuItems = installedModels
    .filter((m) => m.id && m.status !== 'Unknown')
    .map((m) => ({
      label: `${m.name || shortModel(m.id)} (${m.status || 'Installed'})`,
      onClick: () => {
        void handleLoadModel(m.id);
      },
    }));

  const isBusy = Boolean(runningTaskId) || sending || switchingModel;

  return (
    <Theme theme={themes[defaultThemeSlug]} mode={colorMode}>
      <AppShell height="fill" contentPadding={0}>
        <Layout
          height="fill"
          defaultHasDividers
          header={
            <LayoutHeader padding={3}>
              <VStack gap={2}>
                <HStack gap={2} align="center" justify="between">
                  <HStack gap={2} align="center">
                    <Icon icon={CpuChipIcon} size="sm" />
                    <Heading level={4}>Magnitude Chat</Heading>
                    {modelMenuItems.length > 0 && !isBusy ? (
                      <DropdownMenu
                        button={{
                          label: switchingModel ? 'Loading...' : shortModel(activeModel),
                          variant: 'ghost',
                          size: 'sm',
                        }}
                        items={modelMenuItems}
                        menuMaxHeight={260}
                      />
                    ) : (
                      <Badge variant={statusBadgeVariant} label={shortModel(activeModel)} />
                    )}
                  </HStack>
                  <HStack gap={1} align="center">
                    <Button
                      label="New chat"
                      variant="ghost"
                      size="sm"
                      icon={<Icon icon={PlusIcon} size="sm" />}
                      isIconOnly
                      isDisabled={isBusy}
                      onClick={handleNewChat}
                    />
                    {sessionMenuItems.length > 0 && (
                      <DropdownMenu
                        button={{
                          label: sessionMenuLabel,
                          variant: 'secondary',
                          size: 'sm',
                        }}
                        items={sessionMenuItems}
                        menuMaxHeight={280}
                      />
                    )}
                    {selectedConversationId && (
                      <Button
                        label="Delete session"
                        variant="ghost"
                        size="sm"
                        icon={<Icon icon={TrashIcon} size="sm" />}
                        isIconOnly
                        isDisabled={isBusy}
                        onClick={() => void handleDeleteSession()}
                      />
                    )}
                    <Button
                      label="Refresh sessions"
                      variant="ghost"
                      size="sm"
                      icon={<Icon icon={ArrowPathIcon} size="sm" />}
                      isIconOnly
                      onClick={() => void refreshSessions(true)}
                    />
                  </HStack>
                </HStack>

                {(metaMode || metaWorkspace) && (
                  <HStack gap={2} align="center">
                    {metaMode && <Badge variant="info" label={metaMode} />}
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
            </LayoutHeader>
          }
          content={
            <LayoutContent padding={0} isScrollable={false}>
              <VStack gap={0} height="100%" width="100%">
                {runningTaskId && (
                  <Banner
                    status="info"
                    container="section"
                    title={`Phase: ${runningProgress?.phase || 'working'}`}
                    description={liveDescription}
                    icon={<Spinner size="sm" />}
                    endContent={
                      <Button
                        label="Cancel"
                        variant="destructive"
                        size="sm"
                        onClick={() => void handleCancelTask()}
                      />
                    }
                  >
                    {(liveTools.length > 0 || livePreview) && (
                      <VStack gap={2}>
                        {liveTools.length > 0 && (
                          <ChatToolCalls
                            calls={toAstryxToolCalls(liveTools, 'running')}
                            defaultIsExpanded
                          />
                        )}
                        {livePreview && (
                          <CodeBlock code={livePreview} language="text" maxHeight="16vh" />
                        )}
                      </VStack>
                    )}
                  </Banner>
                )}

                {errorText && (
                  <Banner
                    status="error"
                    container="section"
                    title="Magnitude Subagent"
                    description={errorText}
                    isDismissable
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
                          onClick={() =>
                            void handleSendMessage(mismatchRetry.message, {
                              autoLoad: true,
                              conversationId: mismatchRetry.conversationId,
                            })
                          }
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
                        isDisabled={sending && !runningTaskId}
                        placeholder={
                          selectedConversationId
                            ? 'Send a follow-up to the Magnitude subagent...'
                            : 'Start a new local Magnitude chat...'
                        }
                      />
                    }
                  >
                    <ChatMessageList
                      density="compact"
                      isStreaming={isBusy}
                      emptyState={
                        <EmptyState
                          isCompact
                          icon={<Icon icon={ChatBubbleLeftRightIcon} size="lg" />}
                          title="No Magnitude session selected"
                          description="Type below to start a new local chat, or invoke /magnitude-subagent from the main chat for coding tasks."
                        />
                      }
                    >
                      {transcript.map((turn, idx) => {
                        const tools = Array.isArray(turn.tool_calls) ? turn.tool_calls : [];
                        const footerText = [
                          turn.model ? shortModel(turn.model) : '',
                          typeof turn.elapsed_seconds === 'number' ? `${turn.elapsed_seconds}s` : '',
                        ]
                          .filter(Boolean)
                          .join(' · ');

                        return (
                          <VStack key={`${selectedConversationId || 's'}-${idx}`} gap={2}>
                            <ChatMessage sender="user" name="Prompt" density="compact">
                              <ChatMessageBubble>
                                <Markdown density="compact">{turn.prompt || ''}</Markdown>
                              </ChatMessageBubble>
                            </ChatMessage>

                            <ChatMessage sender="assistant" name="Magnitude" density="compact">
                              {tools.length > 0 && (
                                <ChatToolCalls calls={toAstryxToolCalls(tools, 'complete')} />
                              )}
                              <ChatMessageBubble
                                metadata={
                                  footerText ? <ChatMessageMetadata footer={footerText} /> : undefined
                                }
                              >
                                <Markdown density="compact">{turn.text || ''}</Markdown>
                              </ChatMessageBubble>
                            </ChatMessage>
                          </VStack>
                        );
                      })}

                      {sending && pendingPrompt && (
                        <VStack gap={2}>
                          <ChatMessage sender="user" name="Prompt" density="compact">
                            <ChatMessageBubble>
                              <Markdown density="compact">{pendingPrompt}</Markdown>
                            </ChatMessageBubble>
                          </ChatMessage>
                          <ChatMessage sender="assistant" name="Magnitude" density="compact">
                            <ChatMessageBubble variant="ghost">
                              <HStack gap={2} align="center">
                                <Spinner size="sm" />
                                <Text size="sm" color="secondary">
                                  Magnitude is thinking...
                                </Text>
                              </HStack>
                            </ChatMessageBubble>
                          </ChatMessage>
                        </VStack>
                      )}
                    </ChatMessageList>
                  </ChatLayout>
                </StackItem>
              </VStack>
            </LayoutContent>
          }
        />
      </AppShell>
    </Theme>
  );
}
