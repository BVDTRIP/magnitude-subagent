import { type ChatToolCallItem } from '@astryxdesign/core/Chat';
import { CodeBlock } from '@astryxdesign/core/CodeBlock';

import { summarizeArgsTarget, type ToolCallItem } from '../chatState';

export function toAstryxToolCalls(
  calls: ToolCallItem[],
  defaultStatus: 'complete' | 'running' = 'complete',
): ChatToolCallItem[] {
  return calls.map((tc, idx): ChatToolCallItem => ({
    key: `${tc.name}-${idx}`,
    name: tc.name,
    target: summarizeArgsTarget(tc.args),
    status: tc.status ?? defaultStatus,
    resultDetail:
      tc.args && Object.keys(tc.args).length > 0 ? (
        <CodeBlock
          code={JSON.stringify(tc.args, null, 2)}
          language="json"
          maxHeight="30vh"
          isWrapped
        />
      ) : undefined,
  }));
}
