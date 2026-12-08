import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from '@modelcontextprotocol/ext-apps';

interface ToolCallItem {
  name: string;
  args?: Record<string, unknown>;
}

interface Turn {
  prompt: string;
  text: string;
  tool_calls?: ToolCallItem[];
  model?: string;
  mode?: string;
  sandbox_active?: boolean;
  elapsed_seconds?: number;
  timestamp?: number;
}

interface SessionSummary {
  conversation_id: string;
  model?: string;
  mode?: string;
  workspace?: string;
  turn_count?: number;
  last_prompt?: string;
}

interface LiveProgress {
  phase?: string;
  tool_calls?: ToolCallItem[];
  thought_chars?: number;
  thought_preview?: string;
  text_chars?: number;
  text_preview?: string;
  last_activity_seconds_ago?: number;
}

interface AppState {
  magnitudeStatus: string;
  activeModel: string;
  sessions: SessionSummary[];
  selectedConversationId: string | null;
  selectedMeta: Record<string, unknown> | null;
  transcript: Turn[];
  runningTaskId: string | null;
  runningModel: string | null;
  runningElapsed: number;
  runningProgress: LiveProgress | null;
  pendingPrompt: string | null;
  errorText: string | null;
  sending: boolean;
}

const state: AppState = {
  magnitudeStatus: 'loading',
  activeModel: '',
  sessions: [],
  selectedConversationId: null,
  selectedMeta: null,
  transcript: [],
  runningTaskId: null,
  runningModel: null,
  runningElapsed: 0,
  runningProgress: null,
  pendingPrompt: null,
  errorText: null,
  sending: false,
};

let pollTimer: number | null = null;

const app = new App({ name: 'Magnitude Chat', version: '0.1.0' }, {});

function esc(s: unknown): string {
  return String(s ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function shortModel(id: string | undefined | null): string {
  if (!id) return 'No model';
  const last = id.split('/').pop() || id;
  return last.replace(/\.gguf$/i, '').slice(0, 48);
}

function formatText(text: string): string {
  // Lightweight safe formatting: fenced code blocks + inline code + line breaks
  const escaped = esc(text);
  const withBlocks = escaped.replace(
    /```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g,
    (_m, _lang, code) => `<pre class="code-block"><code>${code}</code></pre>`,
  );
  const withInline = withBlocks.replace(/`([^`\n]+)`/g, '<code class="inline-code">$1</code>');
  return withInline.replace(/\n/g, '<br>');
}

function extractResultPayload(result: any): Record<string, any> | null {
  if (!result) return null;
  if (result.structuredContent && typeof result.structuredContent === 'object') {
    return result.structuredContent;
  }
  const firstText = result.content?.find?.((c: any) => c?.type === 'text')?.text;
  if (typeof firstText === 'string') {
    try {
      return JSON.parse(firstText);
    } catch {
      return { text: firstText };
    }
  }
  return null;
}

function stopPolling(): void {
  if (pollTimer !== null) {
    window.clearTimeout(pollTimer);
    pollTimer = null;
  }
}

function schedulePoll(): void {
  stopPolling();
  if (!state.runningTaskId) return;
  pollTimer = window.setTimeout(async () => {
    if (!state.runningTaskId) return;
    try {
      const res = await app.callServerTool({
        name: 'magnitude_task_status',
        arguments: { task_id: state.runningTaskId, wait_seconds: 0 },
      });
      const data = extractResultPayload(res);
      if (data) {
        await applyPayload(data);
      }
    } catch (err) {
      state.errorText = `Poll error: ${err instanceof Error ? err.message : String(err)}`;
      render();
    }
    if (state.runningTaskId) {
      schedulePoll();
    }
  }, 2000);
}

async function refreshSessions(keepSelected = true): Promise<void> {
  try {
    const res = await app.callServerTool({
      name: 'magnitude_ui_list_sessions',
      arguments: {},
    });
    const data = extractResultPayload(res);
    if (!data) return;

    if (data.magnitude?.status === 'ok') {
      state.magnitudeStatus = 'ok';
      state.activeModel = data.magnitude.default_model || '';
    } else if (data.magnitude?.error) {
      state.magnitudeStatus = 'error';
      state.errorText = data.magnitude.detail || data.magnitude.error;
    }

    if (Array.isArray(data.sessions)) {
      state.sessions = data.sessions;
    }

    if (data.busy?.active_task_id && !String(data.busy.active_task_id).startsWith('res-')) {
      state.runningTaskId = data.busy.active_task_id;
      state.runningModel = data.busy.active_model || state.activeModel;
      schedulePoll();
    } else if (!state.sending) {
      state.runningTaskId = null;
      stopPolling();
    }

    if (!keepSelected || !state.selectedConversationId) {
      state.selectedConversationId = state.sessions[0]?.conversation_id || null;
    }
    if (state.selectedConversationId) {
      await loadSession(state.selectedConversationId);
    } else {
      render();
    }
  } catch (err) {
    state.errorText = `Failed to load sessions: ${err instanceof Error ? err.message : String(err)}`;
    render();
  }
}

async function loadSession(conversationId: string): Promise<void> {
  try {
    const res = await app.callServerTool({
      name: 'magnitude_ui_get_session',
      arguments: { conversation_id: conversationId },
    });
    const data = extractResultPayload(res);
    if (data?.status === 'ok') {
      state.selectedConversationId = conversationId;
      state.selectedMeta = data.meta || null;
      state.transcript = Array.isArray(data.transcript) ? data.transcript : [];
      state.errorText = null;
    }
  } catch (err) {
    state.errorText = `Failed to load transcript: ${err instanceof Error ? err.message : String(err)}`;
  }
  render();
}

async function applyPayload(data: Record<string, any>): Promise<void> {
  state.errorText = null;

  // Full open_chat payload
  if (data.view === 'magnitude_chat') {
    if (data.magnitude?.status === 'ok') {
      state.magnitudeStatus = 'ok';
      state.activeModel = data.magnitude.default_model || '';
    } else if (data.magnitude?.error) {
      state.magnitudeStatus = 'error';
      state.errorText = data.magnitude.detail || data.magnitude.error;
    }
    state.sessions = Array.isArray(data.sessions) ? data.sessions : [];
    state.selectedConversationId = data.selected_conversation_id || null;
    state.selectedMeta = data.selected_meta || null;
    state.transcript = Array.isArray(data.transcript) ? data.transcript : [];
    if (data.busy?.active_task_id && !String(data.busy.active_task_id).startsWith('res-')) {
      state.runningTaskId = data.busy.active_task_id;
      state.runningModel = data.busy.active_model || state.activeModel;
      schedulePoll();
    }
    render();
    return;
  }

  // Running task payload
  if (data.status === 'running') {
    state.runningTaskId = data.task_id || null;
    state.runningModel = data.model || state.activeModel;
    state.runningElapsed = Number(data.elapsed_seconds || 0);
    state.runningProgress = data.progress && typeof data.progress === 'object' ? data.progress : state.runningProgress;
    if (data.model) {
      state.magnitudeStatus = 'ok';
      state.activeModel = data.model;
    }
    render();
    schedulePoll();
    return;
  }

  // Completed turn payload
  if (data.status === 'completed') {
    state.runningTaskId = null;
    state.runningProgress = null;
    state.sending = false;
    stopPolling();
    if (data.model) {
      state.magnitudeStatus = 'ok';
      state.activeModel = data.model;
    }
    const convId = data.conversation_id;
    if (convId) {
      state.selectedConversationId = convId;
      // Show turn immediately even before server reload completes
      const syntheticTurn: Turn = {
        prompt: state.pendingPrompt || '(delegated prompt)',
        text: data.text || '',
        tool_calls: Array.isArray(data.tool_calls) ? data.tool_calls : [],
        model: data.model,
        sandbox_active: data.sandbox_active,
        elapsed_seconds: data.elapsed_seconds,
      };
      if (state.transcript.length === 0) {
        state.transcript = [syntheticTurn];
      }
      state.pendingPrompt = null;
      render();
      await refreshSessions(true);
      return;
    }
    render();
    return;
  }

  if (data.status === 'failed' || data.status === 'error' || data.status === 'busy' || data.status === 'cancelled') {
    state.runningTaskId = null;
    state.sending = false;
    stopPolling();
    state.errorText = data.detail || data.error || `Status: ${data.status}`;
    render();
  }
}

async function handleSendFollowUp(): Promise<void> {
  const input = document.getElementById('composer-input') as HTMLTextAreaElement | null;
  if (!input || !state.selectedConversationId || state.sending) return;
  const message = input.value.trim();
  if (!message) return;

  input.value = '';
  state.sending = true;
  state.pendingPrompt = message;
  state.errorText = null;
  render();

  try {
    const res = await app.callServerTool({
      name: 'magnitude_send_message',
      arguments: {
        conversation_id: state.selectedConversationId,
        message,
        wait_seconds: 30,
      },
    });
    const data = extractResultPayload(res);
    if (data) {
      await applyPayload(data);
    }
  } catch (err) {
    state.sending = false;
    state.errorText = `Send failed: ${err instanceof Error ? err.message : String(err)}`;
    render();
  }
}

async function handleCancelTask(): Promise<void> {
  if (!state.runningTaskId) return;
  try {
    const res = await app.callServerTool({
      name: 'magnitude_cancel_task',
      arguments: { task_id: state.runningTaskId },
    });
    const data = extractResultPayload(res);
    if (data) {
      await applyPayload(data);
    }
  } catch (err) {
    state.errorText = `Cancel failed: ${err instanceof Error ? err.message : String(err)}`;
    render();
  }
}

function render(): void {
  const root = document.getElementById('app');
  if (!root) return;

  const dotClass =
    state.magnitudeStatus === 'ok'
      ? 'dot dot-ok'
      : state.magnitudeStatus === 'error'
        ? 'dot dot-err'
        : 'dot dot-idle';

  const sessionOptions = state.sessions
    .map((s) => {
      const selected = s.conversation_id === state.selectedConversationId ? 'selected' : '';
      const label = `${s.mode || 'chat'} · ${s.turn_count ?? 0}t · ${(s.last_prompt || s.conversation_id).slice(0, 44)}`;
      return `<option value="${esc(s.conversation_id)}" ${selected}>${esc(label)}</option>`;
    })
    .join('');

  const metaWorkspace = state.selectedMeta?.workspace ? String(state.selectedMeta.workspace) : '';
  const metaMode = state.selectedMeta?.mode ? String(state.selectedMeta.mode) : '';

  const turnsHtml = state.transcript.length
    ? state.transcript
        .map((turn, idx) => {
          const tools = Array.isArray(turn.tool_calls) ? turn.tool_calls : [];
          const toolsHtml = tools.length
            ? `<details class="tool-box">
                 <summary>${tools.length} tool call${tools.length === 1 ? '' : 's'}</summary>
                 <div class="tool-list">
                   ${tools
                     .map(
                       (tc) =>
                         `<div class="tool-item">
                            <span class="tool-name">${esc(tc.name)}</span>
                            <pre class="tool-args">${esc(JSON.stringify(tc.args || {}, null, 2))}</pre>
                          </div>`,
                     )
                     .join('')}
                 </div>
               </details>`
            : '';
          const metaLine = [
            turn.model ? shortModel(turn.model) : '',
            typeof turn.elapsed_seconds === 'number' ? `${turn.elapsed_seconds}s` : '',
          ]
            .filter(Boolean)
            .join(' · ');

          return `
            <div class="turn" data-turn="${idx}">
              <div class="bubble bubble-user">
                <div class="bubble-label">Prompt</div>
                <div class="bubble-body">${formatText(turn.prompt || '')}</div>
              </div>
              <div class="bubble bubble-assistant">
                <div class="bubble-header">
                  <span class="bubble-label">Magnitude</span>
                  <span class="bubble-meta">${esc(metaLine)}</span>
                </div>
                ${toolsHtml}
                <div class="bubble-body">${formatText(turn.text || '')}</div>
              </div>
            </div>
          `;
        })
        .join('')
    : `<div class="empty-state">
         <p>Nessuna sessione Magnitude selezionata.</p>
         <p class="hint">Chiedi ad Antigravity di delegare un task a Magnitude: la chat apparirà qui in tempo reale.</p>
       </div>`;

  const pendingHtml =
    state.sending && state.pendingPrompt
      ? `<div class="turn">
           <div class="bubble bubble-user">
             <div class="bubble-label">Prompt</div>
             <div class="bubble-body">${formatText(state.pendingPrompt)}</div>
           </div>
           <div class="bubble bubble-assistant bubble-pending">
             <span class="spinner"></span> Magnitude sta elaborando...
           </div>
         </div>`
      : '';

  const livePhase = state.runningProgress?.phase || 'working';
  const liveTools = Array.isArray(state.runningProgress?.tool_calls) ? state.runningProgress!.tool_calls! : [];
  const livePreview = state.runningProgress?.text_preview || state.runningProgress?.thought_preview || '';
  const liveIdle =
    typeof state.runningProgress?.last_activity_seconds_ago === 'number'
      ? ` · ultimo evento ${state.runningProgress.last_activity_seconds_ago}s fa`
      : '';
  const liveToolsStr = liveTools.length
    ? `<div class="live-detail">Tool: ${liveTools.map((t) => `<code>${esc(t.name)}</code>`).join(', ')}</div>`
    : '';
  const livePreviewStr = livePreview
    ? `<div class="live-preview">${esc(livePreview)}</div>`
    : '';

  const runningBanner = state.runningTaskId
    ? `<div class="running-banner">
         <div class="running-col">
           <div class="running-info">
             <span class="spinner"></span>
             <span><strong>${esc(livePhase)}</strong> (${esc(shortModel(state.runningModel))}) · ${state.runningElapsed.toFixed(1)}s${esc(liveIdle)}</span>
           </div>
           ${liveToolsStr}
           ${livePreviewStr}
         </div>
         <button id="cancel-btn" class="btn btn-danger" type="button">Cancel</button>
       </div>`
    : '';

  const errorBanner = state.errorText
    ? `<div class="error-banner">${esc(state.errorText)}</div>`
    : '';

  const composerDisabled = !state.selectedConversationId || state.sending || Boolean(state.runningTaskId);

  root.innerHTML = `
    <div class="shell">
      <header class="topbar">
        <div class="title-row">
          <span class="${dotClass}"></span>
          <strong class="title">Magnitude Subagent</strong>
          <span class="pill">${esc(shortModel(state.activeModel))}</span>
        </div>
        <div class="controls-row">
          <select id="session-select" class="select" ${state.sessions.length ? '' : 'disabled'}>
            ${sessionOptions || '<option value="">No sessions</option>'}
          </select>
          <button id="refresh-btn" class="btn" type="button" title="Refresh">↻</button>
        </div>
        ${
          metaWorkspace || metaMode
            ? `<div class="subbar">
                 ${metaMode ? `<span class="tag">${esc(metaMode)}</span>` : ''}
                 ${metaWorkspace ? `<span class="ws-path" title="${esc(metaWorkspace)}">${esc(metaWorkspace)}</span>` : ''}
               </div>`
            : ''
        }
      </header>
      ${runningBanner}
      ${errorBanner}
      <main id="transcript" class="transcript">
        ${turnsHtml}
        ${pendingHtml}
      </main>
      <footer class="composer">
        <textarea id="composer-input" class="composer-input" rows="2" placeholder="${
          state.selectedConversationId
            ? 'Scrivi un follow-up diretto al subagent Magnitude...'
            : 'Avvia una delega da Antigravity per iniziare una chat'
        }" ${composerDisabled ? 'disabled' : ''}></textarea>
        <button id="send-btn" class="btn btn-primary" type="button" ${composerDisabled ? 'disabled' : ''}>Invia</button>
      </footer>
    </div>
  `;

  const selectEl = document.getElementById('session-select') as HTMLSelectElement | null;
  selectEl?.addEventListener('change', () => {
    if (selectEl.value) {
      void loadSession(selectEl.value);
    }
  });

  document.getElementById('refresh-btn')?.addEventListener('click', () => {
    void refreshSessions(true);
  });

  document.getElementById('cancel-btn')?.addEventListener('click', () => {
    void handleCancelTask();
  });

  document.getElementById('send-btn')?.addEventListener('click', () => {
    void handleSendFollowUp();
  });

  const composerEl = document.getElementById('composer-input') as HTMLTextAreaElement | null;
  composerEl?.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      void handleSendFollowUp();
    }
  });

  const transcriptEl = document.getElementById('transcript');
  if (transcriptEl) {
    transcriptEl.scrollTop = transcriptEl.scrollHeight;
  }
}

// Register MCP App handlers BEFORE connect()
app.ontoolinput = ({ arguments: args }: any) => {
  if (args && typeof args === 'object') {
    const prompt = args.prompt || args.message;
    if (typeof prompt === 'string' && prompt.trim()) {
      state.pendingPrompt = prompt;
      state.sending = true;
      render();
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
  state.sending = false;
  state.runningTaskId = null;
  stopPolling();
  render();
};

app.onhostcontextchanged = (ctx: any) => {
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
};

async function init(): Promise<void> {
  render();
  await app.connect();
  const ctx = app.getHostContext();
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
  // If opened directly without an initial tool result yet, populate from server
  if (state.sessions.length === 0 && !state.sending) {
    await refreshSessions(false);
  }
}

void init();
