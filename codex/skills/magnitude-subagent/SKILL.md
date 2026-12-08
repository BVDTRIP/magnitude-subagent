---
name: magnitude-subagent
description: Delegate coding, research, analysis, or general tasks on demand from Codex to local Magnitude models via the `maglocal` MCP server (with file/shell tools, skills, selective MCP servers, and multi-turn persistence). Use when the user invokes `/magnitude-subagent`, `$magnitude-subagent`, or asks to delegate work to a local Magnitude model.
---

# Magnitude Subagent Delegation (Codex)

Use the `maglocal` MCP server tools to delegate tasks on demand to local models served by Magnitude (`http://127.0.0.1:10100/inference/v1`). Each delegated run executes as an autonomous local agent with file/search/shell tools, skill loading, and multi-turn session persistence.

## Workflow

1. **Check active model (when unsure):** call `magnitude_status` on `maglocal` to verify Magnitude is reachable and see which model is currently `Ready`.
2. **Switch model only if requested:** call `magnitude_load_model(model_id)` or pass `auto_load=True` only when the user explicitly requests a different local model.
3. **Invoke the local subagent:** call `magnitude_invoke_subagent(...)` with:
   - `prompt`: clear, self-contained task description and expected deliverable.
   - `workspace`: **always pass the absolute workspace path** for `coding` (required) and `readonly` tasks.
   - `mode`: `"coding"`, `"readonly"`, or `"chat"`.
   - `profile`: `"lightweight"` for 7B–14B models (or faster MoE runs) and `"full"` for larger models.
   - `skills`: omit (`None`) to auto-load workspace skill directories (`.agents/skills`, `.claude/skills`, `.cursor/skills`, `.codex/skills` when present), or pass explicit skill names/paths.
   - `mcp_servers`: pass only specific MCP server names needed for the task (`maglocal` recursion is blocked automatically).
   - `enable_subagents` / `max_subagent_depth`: for complex multi-step tasks, set `enable_subagents=True` (and optional `max_subagent_depth` `1..3`, default `2`) so the local Magnitude subagent can delegate to specialized child Magnitude subagents (`researcher`, `reviewer`, and `coder` in `coding` mode) on the same local model.
4. **Handle long-running tasks:** if `magnitude_invoke_subagent` returns `{"status": "running", "task_id": "..."}`, poll `magnitude_task_status(task_id, wait_seconds=30)` (which includes live `progress` with `phase`, `tool_calls`, `thought_preview`, and `last_activity_seconds_ago`) until completed.
5. **Continue or inspect a session:** use `magnitude_send_message(conversation_id, message)` to follow up on an existing conversation, or `magnitude_open_chat(conversation_id?)` to retrieve saved session summaries and full turn transcripts.
