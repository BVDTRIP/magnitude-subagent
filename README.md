# magnitude-subagent

An open-source **multi-harness MCP server & Antigravity plugin** that lets AI coding agents invoke **local Magnitude models** on demand as full-capability autonomous subagents — complete with file/search/shell tools, `SKILL.md` loading, selective MCP server mounting, nested child subagents, live progress streaming, multi-turn persistence, and an interactive **Magnitude Chat** MCP App UI.

Powered by the official **`google-antigravity` Python SDK** (`LocalOpenAIAgentConfig`) pointing at [Magnitude](https://magnitude.dev)'s local OpenAI-compatible inference server (`http://127.0.0.1:10100/inference/v1`).

## Features

- **Real Subagents on Local Models**: Runs `localharness` with Magnitude as the LLM brain (`coding`, `readonly`, and `chat` modes; `lightweight` and `full` profiles).
- **Multi-Harness Support**: Works across `antigravity`, `codex`, `claude-code`, `cursor`, `opencode`, `cline`, and `generic` MCP clients with a one-command CLI installer (`harnesses`, `install`, `uninstall`) and cross-harness skill/MCP discovery.
- **Nested / Multi-Subagent Delegation**: Pass `enable_subagents=True` and `max_subagent_depth` (`1..3`, default `2`) to let a Magnitude subagent spawn specialized local child subagents (`researcher`, `reviewer`, and `coder` in `coding` mode) on the same local Magnitude model.
- **Interactive `Magnitude Chat` MCP App UI**: Native Antigravity side-pane (`+` menu), left sidebar, and inline chat view built with `@modelcontextprotocol/ext-apps` — browse sessions, inspect expandable tool calls, watch live thinking/tool progress, cancel tasks, and send follow-up messages directly to the local model.
- **Live Progress Streaming**: `magnitude_task_status` reports real-time `phase` (`starting` → `thinking` → `tool_call` → `responding`), `tool_calls`, `thought_preview`, `text_preview`, and `last_activity_seconds_ago`.
- **On-Demand `/magnitude-subagent` Hook**: Automatically injects delegation instructions and the active workspace path when you type `/magnitude-subagent` (zero overhead on normal messages).
- **Safety & Reliability Guardrails**:
  - Strict `policy.workspace_only` containment for file tools even when `allow_shell=True`.
  - Fail-closed destructive shell command denylist (`rm -rf`, `Remove-Item -Recurse -Force`, `git reset --hard`, `git clean -fdx`, `del /s`, `format`, etc.).
  - Anti-recursion filter stripping `maglocal` / `magnitude-subagent` from child `mcp_servers`.
  - Fail-fast concurrency lock (`MAGNITUDE_MAX_CONCURRENT_TASKS=1`) and `model_mismatch` protection on session resume.
  - Proper MCP `lifespan` teardown so child `localharness` processes are cleaned up on shutdown.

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
│   │   ├── main.py                 # MCPServer (stdio), CLI dispatch & MCP App UI resource/tools
│   │   ├── agent_runner.py         # LocalOpenAIAgentConfig builder, child subagents, policies, session store
│   │   ├── cli_installer.py        # Multi-harness CLI (`harnesses`, `install`, `uninstall`)
│   │   ├── harness_profiles.py     # Harness profile registry & env resolution
│   │   ├── magnitude_client.py     # Magnitude HTTP + CLI Ready-model discovery & loading
│   │   ├── config_loader.py        # Multi-harness skills_paths & allowlisted MCP server loader
│   │   ├── task_manager.py         # Hybrid sync/async runner, live progress, concurrency guard
│   │   └── ui/chat.html            # Pre-built single-file MCP App UI bundle
│   ├── tests/                      # 104 unit tests (pytest + respx)
│   └── scripts/                    # Phase 0 spike & live E2E MCP smoke test
├── ui-src/                         # TypeScript source & esbuild single-file bundler for chat.html
└── codex/                          # Codex skill & UserPromptSubmit hook adapter
```

## Prerequisites

- [Magnitude](https://magnitude.dev) running locally (`http://127.0.0.1:10100`) with at least one model loaded (`Ready`).
- [`uv`](https://docs.astral.sh/uv/) (Python package & venv manager).
- Node.js 20+ (only if rebuilding `ui-src/`).

## Multi-Harness Support & Installation

Supported harnesses: `antigravity`, `codex`, `claude-code`, `cursor`, `opencode`, `cline`, `generic`.

### One-Command CLI Installer

After cloning the repository and syncing `server/`:

```bash
uv --directory server sync

# List supported harnesses and auto-detected paths on this machine
uv --directory server run magnitude-subagent harnesses

# Preview changes without modifying any files
uv --directory server run magnitude-subagent install <harness> --dry-run

# Install SKILL.md and MCP config entry (creates .bak backup if config exists)
uv --directory server run magnitude-subagent install <harness>

# Uninstall SKILL.md and MCP config entry
uv --directory server run magnitude-subagent uninstall <harness>
```

For `generic`, `install generic` writes the skill under `~/.agents/skills/magnitude-subagent/SKILL.md` and prints a standard `mcpServers` JSON snippet you can paste into any MCP-compatible client.

### Antigravity Quickstart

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
   - Open **Magnitude Chat** from the side pane `+` menu or left sidebar.

### Codex Quickstart

1. Run the one-command installer:
   ```bash
   uv --directory ~/.gemini/config/plugins/magnitude-subagent/server run magnitude-subagent install codex
   ```
   (Or register manually with `codex mcp add maglocal ...` and copy `codex/skills/magnitude-subagent/SKILL.md` to `~/.codex/skills/magnitude-subagent/SKILL.md`.)
2. Optionally copy `codex/hooks/magnitude_subagent_prompt_submit.py` → `~/.codex/hooks/magnitude_subagent_prompt_submit.py` and add the `UserPromptSubmit` entry to `~/.codex/hooks.json` (approve the hook when Codex prompts on first run).

## Nested / Multi-Subagent Delegation

For complex multi-step tasks (e.g. exploring a module, implementing a change, and reviewing it), set `enable_subagents=True` on `magnitude_invoke_subagent`. The parent local Magnitude subagent can then dispatch specialized child subagents running on the **same local Magnitude model**:

- `researcher`: Read-only explorer for inspecting files, searching symbols, and gathering context.
- `reviewer`: Read-only code and design reviewer focused on bugs, edge cases, and verification gaps.
- `coder`: Implementation subagent (enabled when `mode="coding"` with a `workspace`) for surgical edits and workspace verification.

Control nesting depth with `max_subagent_depth` (`1..3`, default `2`). Depth `1` allows direct children only; `2` or `3` lets child subagents further delegate up to the configured depth. `enable_subagents` and `max_subagent_depth` are persisted with the session for `magnitude_send_message`.

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `MAGNITUDE_HARNESS` | `auto` | Active harness profile (`auto`, `antigravity`, `codex`, `claude-code`, `cursor`, `opencode`, `cline`, `generic`). `auto` uses Antigravity plus any detected harness skill/MCP paths. |
| `MAGNITUDE_SKILL_ROOTS` | *(unset)* | Optional `os.pathsep`-delimited (`;` on Windows, `:` on POSIX) list of skill directories prepended to the active harness's `skill_roots`. |
| `MAGNITUDE_MCP_CONFIG_PATHS` | *(unset)* | Optional `os.pathsep`-delimited list of MCP config files (`json` or `toml`) prepended to the active harness's `mcp_config_paths`. |
| `MAGNITUDE_BASE_URL` | `http://127.0.0.1:10100/inference/v1` | Magnitude OpenAI-compatible inference base URL. |
| `MAGNITUDE_MAX_CONCURRENT_TASKS` | `1` | Maximum concurrent Magnitude subagent tasks before returning `status: "busy"`. |

## MCP Tools

| Tool | Description |
|---|---|
| `magnitude_status` | Checks Magnitude reachability, `Ready` active model(s), installed catalog, and active `harness` / `skill_roots` |
| `magnitude_load_model` | Loads a specific Magnitude model by ID (blocked while a task is running) |
| `magnitude_invoke_subagent` | Runs a local Magnitude model as an Antigravity SDK subagent (`coding`/`readonly`/`chat`, optional `enable_subagents` & `max_subagent_depth`, hybrid sync/async) |
| `magnitude_send_message` | Resumes a persisted conversation by `conversation_id` (checks `model_mismatch`) |
| `magnitude_task_status` | Polls a running task with live `progress` (`phase`, `tool_calls`, `thought_preview`, `last_activity_seconds_ago`) |
| `magnitude_cancel_task` | Cancels an in-flight subagent task cleanly |
| `magnitude_open_chat` | Opens the interactive **Magnitude Chat** MCP App UI (or returns structured transcript JSON in non-UI hosts) |

## Development & Testing

```bash
# Run unit test suite (104 tests)
uv --directory server sync --dev
uv --directory server run pytest -v

# Rebuild the single-file Magnitude Chat UI
cd ui-src && npm install && npm run build

# Run live end-to-end MCP stdio smoke test (requires Magnitude running)
uv --directory server run python scripts/smoke_mcp_e2e.py
```

## License

MIT — see [LICENSE](LICENSE).
