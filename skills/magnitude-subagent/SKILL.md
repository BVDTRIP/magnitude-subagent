---
name: magnitude-subagent
description: Delegate coding, research, analysis, or general tasks on demand to local Magnitude models running as full-capability Antigravity SDK subagents (with built-in tools, skills, selective MCP servers, and multi-turn persistence). Use when the user asks to run a task on Magnitude or delegate to a local model instead of Antigravity cloud models.
---

# Magnitude Subagent Delegation

Use the `magnitude-subagent` MCP tools to delegate tasks on demand to local models served by Magnitude (`http://127.0.0.1:10100/inference/v1`). Each delegated run executes inside the official `google-antigravity` SDK (`LocalOpenAIAgentConfig`), giving the local model real Antigravity tools, skills, and selective MCP access.

## Workflow

1. **Check active model (when unsure):** call `magnitude_status` to verify Magnitude is reachable and see which model is currently loaded.
2. **Switch model only if requested:** call `magnitude_load_model(model_id)` or pass `auto_load=True` only when the user explicitly wants a different local model loaded.
3. **Invoke the subagent:** call `magnitude_invoke_subagent(...)` with:
   - `prompt`: clear, self-contained task description and expected deliverable.
   - `workspace`: **always pass the absolute workspace path** for `coding` (required) and `readonly` tasks.
   - `mode`:
     - `"coding"` for reading/editing/creating files (pass `allow_shell=True` only when tests/commands are needed; destructive commands are blocked by denylist).
     - `"readonly"` for code exploration, review, or analysis without mutations.
     - `"chat"` for pure reasoning, writing, or drafting without filesystem tools.
   - `profile`: default to `"lightweight"` for 7B–14B models (e.g. Qwen3.5 9B) and use `"full"` for larger 30B+ models.
   - `skills`: omit (`None`) to auto-load workspace skill directories (`.agents/skills`, `.claude/skills`, `.cursor/skills`, `.codex/skills` when present), or pass explicit skill names/paths needed for the task — never dump all global skills onto a small local model.
   - `mcp_servers`: pass only the specific MCP server names needed for the task (recursion into `magnitude-subagent` is automatically blocked).
   - `enable_subagents` / `max_subagent_depth`: for complex multi-step tasks, set `enable_subagents=True` (and optional `max_subagent_depth` `1..3`, default `2`) so the local Magnitude subagent can delegate to specialized child Magnitude subagents (`researcher`, `reviewer`, and `coder` in `coding` mode) on the same local model.
4. **Handle long-running tasks:** if `magnitude_invoke_subagent` returns `{"status": "running", "task_id": "..."}`, poll `magnitude_task_status(task_id, wait_seconds=30)` until `status` is `"completed"`, `"failed"`, or `"cancelled"`.
5. **Continue a session:** use `magnitude_send_message(conversation_id, message)` to follow up on an existing subagent conversation without losing context.
6. **Interactive Chat UI:** `magnitude_invoke_subagent` and `magnitude_send_message` render an interactive Magnitude Chat view inline, and `magnitude_open_chat(conversation_id?)` opens the full **Magnitude Chat** panel in Antigravity's side pane (`+` menu) or left sidebar.
7. **Concurrency:** Magnitude defaults to 1 active subagent task at a time; if a call returns `status: "busy"`, wait for the reported `active_task_id` before starting another task or loading a different model.
