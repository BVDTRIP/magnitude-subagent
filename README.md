<p align="center">
  <img src="docs/assets/hero.svg" width="880" alt="magnitude-subagent — Local Magnitude models for Antigravity and Codex">
</p>

<p align="center">
  <a href="#quickstart">Quickstart</a> ·
  <a href="#features">Features</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="#mcp-tools">MCP tools</a> ·
  <a href="#development--testing">Development</a> ·
  <a href="#license">License</a>
</p>

# magnitude-subagent

An open-source **Antigravity plugin & MCP server** (with **Codex** adapter included) that lets cloud AI agents invoke **local Magnitude models** on demand as full-capability autonomous subagents — complete with file/search/shell tools, Antigravity `SKILL.md` loading, selective MCP server mounting, live progress streaming, multi-turn persistence, and an interactive **Magnitude Chat** MCP App UI.

Powered by the official **`google-antigravity` Python SDK** (`LocalOpenAIAgentConfig`) pointing at [Magnitude](https://magnitude.dev)'s local OpenAI-compatible inference server (`http://127.0.0.1:10100/inference/v1`).

## Quickstart

### Prerequisites

- [Magnitude](https://magnitude.dev) running locally (`http://127.0.0.1:10100`) with at least one model loaded (`Ready`).
- [`uv`](https://docs.astral.sh/uv/) (Python package & venv manager).
- Node.js 20+ with npm (only if rebuilding `ui-src/`).

### Installation (Antigravity)

1. Clone into Antigravity's global plugins directory:
   ```bash
   git clone https://github.com/BVDTRIP/magnitude-subagent.git ~/.gemini/config/plugins/magnitude-subagent
   ```
2. Sync the isolated Python environment:
   ```bash
   uv --directory ~/.gemini/config/plugins/magnitude-subagent/server sync
   ```
3. Reload Antigravity (or open a new chat).
   - Type `/magnitude-subagent <your task>` to delegate immediately.
   - Open **Magnitude Chat** from the side pane `+` menu or the global app entry.

### Installation (Codex)

The command below assumes you cloned the repository and ran the sync command from the Antigravity steps above. If you cloned it elsewhere, use that checkout's server directory in the command.

1. Register the MCP server:
   ```bash
   codex mcp add maglocal \
     --env MAGNITUDE_BASE_URL=http://127.0.0.1:10100/inference/v1 \
     --env MAGNITUDE_MAX_CONCURRENT_TASKS=1 \
     -- uv --directory ~/.gemini/config/plugins/magnitude-subagent/server run --no-sync magnitude-subagent
   ```
2. Copy the Codex skill and hook:
   - `codex/skills/magnitude-subagent/SKILL.md` → `~/.codex/skills/magnitude-subagent/SKILL.md`
   - `codex/hooks/magnitude_subagent_prompt_submit.py` → `~/.codex/hooks/magnitude_subagent_prompt_submit.py`
3. Add the `UserPromptSubmit` entry to `~/.codex/hooks.json` pointing to `magnitude_subagent_prompt_submit.py` and approve the hook when Codex prompts on first run.

## Features

- **Real Antigravity Subagents on Local Models**: Runs `localharness` with Magnitude as the LLM brain (`coding`, `readonly`, and `chat` modes; `lightweight` and `full` profiles).
- **Interactive `Magnitude Chat` MCP App UI**: React and Astryx MCP App built with `@modelcontextprotocol/ext-apps`, accessible from the Antigravity side pane (`+` menu) and global app entry — browse sessions, inspect expandable tool calls, watch live thinking/tool progress, cancel tasks, and send follow-up messages directly to the local model.
- **Live Progress Streaming**: `magnitude_task_status` reports real-time `phase` (`starting` → `thinking` → `tool_call` → `responding`), `tool_calls`, `thought_preview`, `text_preview`, and `last_activity_seconds_ago`.
- **On-Demand `/magnitude-subagent` Hook**: Automatically injects delegation instructions and the active workspace path when you type `/magnitude-subagent` (zero overhead on normal messages).
- **Safety & Reliability Guardrails**:
  - Strict `policy.workspace_only` containment for file tools even when `allow_shell=True`.
  - Fail-closed destructive shell command denylist (`rm -rf`, `Remove-Item -Recurse -Force`, `git reset --hard`, `git clean -fdx`, `del /s`, `format`, etc.).
  - Anti-recursion filter stripping `maglocal` / `magnitude-subagent` from child `mcp_servers`.
  - Fail-fast concurrency lock (`MAGNITUDE_MAX_CONCURRENT_TASKS=1`) and `model_mismatch` protection on session resume.
  - Proper MCP `lifespan` teardown so child `localharness` processes are cleaned up on shutdown.
- **Codex Support Included**: Ready-to-use Codex `SKILL.md` and `UserPromptSubmit` hook under `codex/`.

## Architecture

The Antigravity [invocation hook](hooks/pre_invocation.py) and the Codex [prompt hook](codex/hooks/magnitude_subagent_prompt_submit.py) give the host delegation instructions. The host then calls the MCP server.

```mermaid
flowchart TD
    Hosts["Antigravity / Codex"] -->|MCP over stdio| Server["MCP server · main.py"]
    Server -->|magnitude_open_chat| Chat["Magnitude Chat · React and Astryx"]
    Chat -->|MCP app tools| Server
    Server -->|resolve or load model| Models["Model client · magnitude_client.py"]
    Server -->|invoke or resume| Tasks["Task manager · task_manager.py"]
    Tasks -->|run turn| Runner["Agent runner · agent_runner.py"]
    Runner -->|resolve skills and MCP servers| Config["Config loader · config_loader.py"]
    Runner -->|read and persist conversation| Sessions["Session store · agent_runner.py"]
    Runner -->|configure and run| SDK["Antigravity SDK · localharness"]
    SDK -->|inference| Magnitude["Local Magnitude"]
    Models -->|HTTP and CLI| Magnitude
```

| Module | Responsibility |
|---|---|
| [MCP server](server/src/magnitude_subagent/main.py) | Exposes tools over stdio and serves the Magnitude Chat UI. |
| [Task manager](server/src/magnitude_subagent/task_manager.py) | Reserves capacity, runs tasks, tracks progress, and handles cancellation. |
| [Agent runner and session store](server/src/magnitude_subagent/agent_runner.py) | Build the Antigravity SDK configuration, execute turns, and persist session metadata and transcripts. |
| [Config loader](server/src/magnitude_subagent/config_loader.py) | Resolves skill paths and loads allowlisted MCP servers. |
| [Model client](server/src/magnitude_subagent/magnitude_client.py) | Checks HTTP reachability and uses the Magnitude CLI for model discovery and loading when available. |
| [Magnitude Chat source](ui-src/src/MagnitudeChatPage.tsx) | Calls MCP tools for sessions, follow-ups, progress, and cancellation. [Vite](ui-src/vite.config.ts) builds the React entry point into the [single-file HTML resource](server/src/magnitude_subagent/ui/chat.html) served by the MCP server. |

The [GitDiagram overview](https://gitdiagram.com/bvdtrip/magnitude-subagent) still shows the previous chat source. The links above point to the current implementation.

## Repository Structure

```text
magnitude-subagent/
├── plugin.json                     # Antigravity plugin manifest
├── mcp_config.json                 # Antigravity MCP server config (uses ${PLUGIN_ROOT})
├── hooks.json                      # Antigravity PreInvocation hook for /magnitude-subagent
├── hooks/
│   └── pre_invocation.py
├── skills/
│   └── magnitude-subagent/
│       └── SKILL.md                # Antigravity skill
├── server/                         # Isolated uv Python MCP server (google-antigravity + mcp)
│   ├── pyproject.toml
│   ├── src/magnitude_subagent/
│   │   ├── main.py                 # MCPServer (stdio) + MCP App UI resource & tools
│   │   ├── agent_runner.py         # LocalOpenAIAgentConfig builder, policies, session store
│   │   ├── magnitude_client.py     # Magnitude HTTP + CLI Ready-model discovery & loading
│   │   ├── config_loader.py        # Safe skills_paths & allowlisted MCP server loader
│   │   ├── task_manager.py         # Hybrid sync/async runner, live progress, concurrency guard
│   │   └── ui/chat.html            # Pre-built single-file MCP App UI bundle
│   ├── tests/                      # Unit tests (pytest + respx)
│   └── scripts/                    # Phase 0 spike & live E2E MCP smoke test
├── ui-src/                         # React, Astryx & Vite single-file build for chat.html
└── codex/                          # Codex skill & UserPromptSubmit hook adapter
```

## MCP Tools

| Tool | Description |
|---|---|
| `magnitude_status` | Checks Magnitude reachability, `Ready` active model(s), and installed catalog |
| `magnitude_load_model` | Loads a specific Magnitude model by ID (blocked while a task is running) |
| `magnitude_invoke_subagent` | Runs a local Magnitude model as an Antigravity SDK subagent (`coding`/`readonly`/`chat`, hybrid sync/async) |
| `magnitude_send_message` | Resumes a persisted conversation by `conversation_id` (checks `model_mismatch`) |
| `magnitude_task_status` | Polls a running task with live `progress` (`phase`, `tool_calls`, `thought_preview`, `last_activity_seconds_ago`) |
| `magnitude_cancel_task` | Cancels an in-flight subagent task cleanly |
| `magnitude_open_chat` | Opens the interactive **Magnitude Chat** MCP App UI (or returns structured transcript JSON in non-UI hosts) |

## Development & Testing

```bash
# Run the unit test suite
uv --directory server sync --dev
uv --directory server run pytest -v

# Rebuild the single-file Magnitude Chat UI
(cd ui-src && npm install && npm run build)

# Run live end-to-end MCP stdio smoke test (requires Magnitude running)
uv --directory server run python scripts/smoke_mcp_e2e.py
```

## License

MIT — see [LICENSE](LICENSE).
