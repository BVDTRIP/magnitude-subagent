import { Banner } from '@astryxdesign/core/Banner';
import { Button } from '@astryxdesign/core/Button';
import { ChatToolCalls } from '@astryxdesign/core/Chat';
import { CodeBlock } from '@astryxdesign/core/CodeBlock';
import { VStack } from '@astryxdesign/core/Layout';
import { Spinner } from '@astryxdesign/core/Spinner';

import { formatLiveRunDescription, type LiveProgress } from '../chatState';
import { toAstryxToolCalls } from './toolCalls';

export interface LiveRunBannerProps {
  model: string | null;
  activeModel: string;
  elapsedSeconds: number;
  progress: LiveProgress | null;
  isCancelling: boolean;
  onCancel: () => void | Promise<void>;
}

/**
 * Pure-Astryx collapsible banner for an active Magnitude task.
 *
 * Keeps live tool calls and streaming output behind an opt-in expand toggle
 * (`collapsible={{ defaultIsOpen: false }}`) so narrow side panes preserve
 * space for ChatLayout and ChatComposer.
 */
export function LiveRunBanner({
  model,
  activeModel,
  elapsedSeconds,
  progress,
  isCancelling,
  onCancel,
}: LiveRunBannerProps) {
  const liveTools = Array.isArray(progress?.tool_calls) ? progress.tool_calls : [];
  const livePreview = progress?.text_preview || progress?.thought_preview || '';
  const hasDetails = liveTools.length > 0 || Boolean(livePreview);

  const liveDescription = formatLiveRunDescription({
    model,
    activeModel,
    elapsedSeconds,
    lastActivitySecondsAgo: progress?.last_activity_seconds_ago,
    toolCallCount: liveTools.length,
  });

  return (
    <Banner
      status="info"
      container="section"
      title={`Phase: ${progress?.phase || 'working'}`}
      description={liveDescription}
      icon={<Spinner size="sm" />}
      collapsible={hasDetails ? { defaultIsOpen: false } : false}
      endContent={
        <Button
          label={isCancelling ? 'Cancelling...' : 'Cancel'}
          variant="destructive"
          size="sm"
          isLoading={isCancelling}
          isDisabled={isCancelling}
          onClick={() => void onCancel()}
        />
      }
    >
      {hasDetails ? (
        <VStack gap={2}>
          {liveTools.length > 0 && (
            <ChatToolCalls
              calls={toAstryxToolCalls(liveTools, 'running')}
              defaultIsExpanded
            />
          )}
          {livePreview && (
            <CodeBlock
              code={livePreview}
              language="text"
              maxHeight="16vh"
              isWrapped
            />
          )}
        </VStack>
      ) : undefined}
    </Banner>
  );
}
