import { Fragment, useCallback, useEffect, useRef, useState } from 'react';

import { Button } from '@astryxdesign/core/Button';
import { Collapsible } from '@astryxdesign/core/Collapsible';
import {
  ChatMessage,
  ChatMessageBubble,
  ChatMessageList,
  ChatMessageMetadata,
  ChatToolCalls,
} from '@astryxdesign/core/Chat';
import { EmptyState } from '@astryxdesign/core/EmptyState';
import { Icon } from '@astryxdesign/core/Icon';
import { List, ListItem } from '@astryxdesign/core/List';
import { HStack } from '@astryxdesign/core/Layout';
import { Markdown } from '@astryxdesign/core/Markdown';
import { Spinner } from '@astryxdesign/core/Spinner';
import { Text } from '@astryxdesign/core/Text';

import {
  ChatBubbleLeftRightIcon,
  CheckIcon,
  ClipboardDocumentIcon,
} from '@heroicons/react/24/outline';

import { parseChildResults, shortModel, type Turn } from '../chatState';
import { toAstryxToolCalls } from './toolCalls';

export interface ChatTranscriptProps {
  selectedConversationId: string | null;
  transcript: Turn[];
  sending: boolean;
  pendingPrompt: string | null;
  isBusy: boolean;
}

export function formatTurnMetadataFooter(turn: Pick<Turn, 'model' | 'elapsed_seconds'>): string {
  return [
    turn.model ? shortModel(turn.model) : '',
    typeof turn.elapsed_seconds === 'number' ? `${turn.elapsed_seconds}s` : '',
  ]
    .filter(Boolean)
    .join(' · ');
}

export async function copyTextToClipboard(text: string): Promise<boolean> {
  if (!text) return false;
  if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // Fall through to execCommand fallback for sandboxed iframes.
    }
  }
  if (typeof document === 'undefined' || !document.body) {
    return false;
  }
  const textarea = document.createElement('textarea');
  textarea.value = text;
  textarea.setAttribute('readonly', '');
  textarea.setAttribute('aria-hidden', 'true');
  document.body.appendChild(textarea);
  try {
    textarea.focus();
    textarea.select();
    return typeof document.execCommand === 'function' ? document.execCommand('copy') : false;
  } catch {
    return false;
  } finally {
    document.body.removeChild(textarea);
  }
}

export function ChatTranscript({
  selectedConversationId,
  transcript,
  sending,
  pendingPrompt,
  isBusy,
}: ChatTranscriptProps) {
  const [copiedTurnKey, setCopiedTurnKey] = useState<string | null>(null);
  const copiedTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (copiedTimerRef.current !== null) {
        window.clearTimeout(copiedTimerRef.current);
      }
    };
  }, []);

  const handleCopy = useCallback(async (turnKey: string, text: string) => {
    const copied = await copyTextToClipboard(text);
    if (!copied) return;
    setCopiedTurnKey(turnKey);
    if (copiedTimerRef.current !== null) {
      window.clearTimeout(copiedTimerRef.current);
    }
    copiedTimerRef.current = window.setTimeout(() => {
      setCopiedTurnKey((current) => (current === turnKey ? null : current));
      copiedTimerRef.current = null;
    }, 2000);
  }, []);

  const hasPendingTurn = Boolean(sending && pendingPrompt);
  const hasMessages = transcript.length > 0 || hasPendingTurn;

  return (
    <ChatMessageList
      density="compact"
      isStreaming={isBusy}
      emptyState={
        !hasMessages ? (
          <EmptyState
            isCompact
            icon={<Icon icon={ChatBubbleLeftRightIcon} size="lg" />}
            title="No Magnitude session selected"
            description="Type below to start a new local chat, or invoke /magnitude-subagent from the main chat for coding tasks."
          />
        ) : undefined
      }
    >
      {transcript.map((turn, idx) => {
        const tools = Array.isArray(turn.tool_calls) ? turn.tool_calls : [];
        const childResults = parseChildResults(turn.child_results);
        const footerText = formatTurnMetadataFooter(turn);
        const turnKey = `${selectedConversationId || 's'}-${idx}`;
        const copyText = turn.text || '';
        const isCopied = copiedTurnKey === turnKey;
        const hasMetadata = Boolean(copyText || footerText);

        return (
          <Fragment key={turnKey}>
            {typeof turn.prompt === 'string' && <ChatMessage sender="user" name="Prompt" density="compact">
              <ChatMessageBubble>
                <Markdown density="compact">{turn.prompt || ''}</Markdown>
              </ChatMessageBubble>
            </ChatMessage>}

            {(typeof turn.text === 'string' || tools.length > 0 || childResults.length > 0) && <ChatMessage sender="assistant" name="Magnitude" density="compact">
              {tools.length > 0 && (
                <ChatToolCalls calls={toAstryxToolCalls(tools, 'complete')} />
              )}
              <ChatMessageBubble
                metadata={
                  hasMetadata ? (
                    <ChatMessageMetadata
                      footer={
                        <HStack gap={1} align="center">
                          {copyText && (
                            <Button
                              label={isCopied ? 'Copied response' : 'Copy response'}
                              tooltip={isCopied ? 'Copied to clipboard' : 'Copy response'}
                              variant="ghost"
                              size="sm"
                              icon={
                                <Icon
                                  icon={isCopied ? CheckIcon : ClipboardDocumentIcon}
                                  size="sm"
                                />
                              }
                              isIconOnly
                              onClick={() => void handleCopy(turnKey, copyText)}
                            />
                          )}
                          {isCopied && (
                            <Text type="supporting" color="accent">
                              Copied
                            </Text>
                          )}
                          {footerText && (
                            <Text type="supporting" color="secondary">
                              {footerText}
                            </Text>
                          )}
                        </HStack>
                      }
                    />
                  ) : undefined
                }
              >
                <Markdown density="compact">{copyText}</Markdown>
              </ChatMessageBubble>
              {childResults.length > 0 && (
                <Collapsible
                  trigger={<Text type="supporting">Subagent results ({childResults.length})</Text>}
                  defaultIsOpen={false}
                >
                  <List density="compact" listStyle="decimal">
                    {childResults.map((result, resultIdx) => (
                      <ListItem
                        key={`${result.trajectory_id}-${resultIdx}`}
                        label={
                          <Text type="supporting" color="secondary">
                            {result.trajectory_id} · {result.status}
                            {result.parent_trajectory_id ? ` · parent ${result.parent_trajectory_id}` : ''}
                          </Text>
                        }
                        description={<Markdown density="compact">{result.text}</Markdown>}
                      />
                    ))}
                  </List>
                </Collapsible>
              )}
            </ChatMessage>}
          </Fragment>
        );
      })}

      {hasPendingTurn && pendingPrompt && (
        <Fragment key="pending-turn">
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
        </Fragment>
      )}
    </ChatMessageList>
  );
}
