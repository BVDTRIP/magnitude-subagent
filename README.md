<p align="center">
  <img src="docs/assets/hero.svg" width="880" alt="magnitude-subagent — Local Magnitude models across MCP clients">
</p>

<p align="center">
  <strong>Delegate coding, read-only audits, and multi-turn tasks to local <a href="https://magnitude.dev">Magnitude</a> models over MCP.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/MCP-stdio%20%2B%20Apps-6d56e8?style=flat-square" alt="MCP">
  <img src="https://img.shields.io/badge/Python-3.11--3.13-3776ab?style=flat-square" alt="Python 3.11-3.13">
  <img src="https://img.shields.io/badge/Clients-Antigravity%20%C2%B7%20Codex%20%C2%B7%20Claude%20%C2%B7%20Cursor%20%C2%B7%20OpenCode%20%C2%B7%20Cline-222226?style=flat-square" alt="Supported clients">
  <img src="https://img.shields.io/badge/Inference-100%25%20Local-2ea043?style=flat-square" alt="100% Local Inference">
</p>

<p align="center">
  <a href="#see-it-in-action">Demo</a> ·
  <a href="#quickstart">Quickstart</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="#nested-delegation">Nested delegation</a> ·
  <a href="#environment-variables">Configuration</a> ·
  <a href="#mcp-tools">MCP tools</a> ·
  <a href="#development--testing">Development</a>
</p>

# magnitude-subagent

Delegate tasks from your coding client to a local [Magnitude](https://magnitude.dev) model over MCP. The server runs agent turns with the `google-antigravity` SDK and Magnitude’s OpenAI-compatible endpoint. It supports `coding`, `readonly`, and `chat` modes, live task progress, and resumable sessions.

## See It in Action

<p align="center">
  <a href="https://github.com/BVDTRIP/magnitude-subagent/releases/download/launch-film/handoff-cinematic-landscape.mp4">
    <img src="docs/assets/launch-film-preview.gif" width="880" alt="magnitude-subagent launch film — Codex Desktop delegating a read-only code review to a local Qwen3.5 model over MCP">
  </a>
</p>

<p align="center">
  <sub>
    <strong>The Handoff</strong> — Codex Desktop invoking <code>magnitude_invoke_subagent</code> (<code>readonly</code> · <code>lightweight</code> · <code>Qwen3.5-4B-UD-Q4_K_XL</code>) with live tool calls and verified response.<br/>
    <a href="https://github.com/BVDTRIP/magnitude-subagent/releases/download/launch-film/handoff-cinematic-landscape.mp4"><strong>▶ Watch full 1080p film with audio (MP4)</strong></a>
  </sub>
</p>

## Quickstart

[![Magnitude Subagent MCP server](https://mcprush.com/badge/magnitude-subagent-mcp/card.svg)](https://mcprush.com/to/magnitude-subagent-mcp?ref=badge)

[View the MCPRush listing](https://mcprush.com/bvdtrip/magnitude-subagent-mcp) for a catalog overview, or follow the steps below to install locally.

Start Magnitude with a model in the `Ready` state. You need [uv](https://docs.astral.sh/uv/) and Python 3.11–3.13 for the server. Node.js 20+ and npm are needed only to rebuild the chat UI.

```bash
git clone https://github.com/BVDTRIP/magnitude-subagent.git
cd magnitude-subagent
uv --directory server sync
uv --directory server run magnitude-subagent harnesses
```

Choose the installer profile for your client. This example previews the Codex changes before writing them.

```bash
uv --directory server run magnitude-subagent install codex --dry-run
uv --directory server run magnitude-subagent install codex
```

| Client | Installer profile |
|---|---|
| Antigravity | `antigravity` |
| Codex | `codex` |
| Claude Code | `claude-code` |
| Cursor | `cursor` |
| OpenCode | `opencode` |
| Cline | `cline` |
| Other MCP clients | `generic` |

The installer writes a skill and registers the server as `maglocal` by default. It backs up an existing config file with a `.bak` suffix. The `generic` profile writes the skill under `~/.agents/skills/magnitude-subagent/` and prints a JSON snippet for manual registration.

Reload your client and call `magnitude_status` to check the active harness and model. Then call `magnitude_invoke_subagent` with a prompt. To remove an installer-managed registration, run `uv --directory server run magnitude-subagent uninstall codex` with the profile you installed.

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
   - Open **Magnitude Chat** from the side pane `+` menu or the global app entry.

### Codex Quickstart

1. From a checkout with a synced server environment, run the installer:
   ```bash
   uv --directory ~/.gemini/config/plugins/magnitude-subagent/server run magnitude-subagent install codex
   ```
2. Optionally copy `codex/hooks/magnitude_subagent_prompt_submit.py` → `~/.codex/hooks/magnitude_subagent_prompt_submit.py` and add the `UserPromptSubmit` entry to `~/.codex/hooks.json` (approve the hook when Codex prompts on first run).

<details>
<summary>Manual Codex MCP registration</summary>

Run from the checkout root after syncing the Python environment. Use the absolute path to this checkout’s `server` directory so the command works from any workspace.

```bash
codex mcp add maglocal \
  --env MAGNITUDE_BASE_URL=http://127.0.0.1:10100/inference/v1 \
  --env MAGNITUDE_MAX_CONCURRENT_TASKS=1 \
  -- uv --directory "$PWD/server" run --no-sync magnitude-subagent
```

Install the [Codex skill](codex/skills/magnitude-subagent/SKILL.md) under `~/.codex/skills/magnitude-subagent/`.

</details>

The installer records ownership of the skill and MCP entry it creates. It reports a
conflict if an existing file or entry is unmanaged or has changed. For a legacy installation
without an ownership record, review and back up the existing skill and named MCP entry, then
move them aside before reinstalling. Uninstall preserves unmanaged and locally edited artifacts.

## Agent workflow

- **Task execution** supports `coding`, `readonly` and `chat` modes with `lightweight` and `full` profiles. The runner can load skills and selectively mount allowlisted MCP servers.
- **Progress and continuity** come from `magnitude_task_status` and `magnitude_send_message`. Poll for phases, tool calls and response previews. Resume by conversation ID with model consistency checks.
- **Magnitude Chat** is an Antigravity MCP App with live progress, session history, follow-ups, cancellation, saved-session deletion and model switching when idle.
- **Workspace controls** include workspace-scoped file tools, a destructive-command denylist, filtering self-references from mounted MCP servers, and a concurrency limit. Server shutdown cleans up managed tasks.

## Architecture

```mermaid
flowchart TD
    CLI["Installer CLI"] -->|registers MCP and skill| Host["Coding client"]
    CLI --> Profiles["Harness profiles"]
    Host -->|MCP over stdio| MCP["MCP server"]
    MCP -->|serves app| Chat["Magnitude Chat"]
    Chat -->|calls MCP tools| MCP
    MCP --> Models["Model discovery and loading"]
    MCP --> Tasks["Task manager"]
    Tasks --> Runner["Agent runner"]
    Runner --> Config["Skills and allowlisted MCP loading"]
    Config --> Profiles
    Runner --> Sessions["Session store"]
    Runner --> SDK["Antigravity SDK"]
    SDK -->|optional bounded delegation| Children["Local child subagents"]
    SDK -->|inference| Magnitude["Local Magnitude"]
    Children -->|same model| Magnitude
    Models -->|HTTP and CLI| Magnitude
```

| Module | Responsibility |
|---|---|
| [CLI installer](server/src/magnitude_subagent/cli_installer.py) | Lists supported profiles and installs or removes client configuration and skills. |
| [Harness profiles](server/src/magnitude_subagent/harness_profiles.py) and [config loader](server/src/magnitude_subagent/config_loader.py) | Resolve client-specific paths, discover skills and read allowlisted MCP configuration from JSON or TOML. |
| [MCP server](server/src/magnitude_subagent/main.py) and [task manager](server/src/magnitude_subagent/task_manager.py) | Register tools, reserve capacity, run tasks, report progress and handle cancellation. |
| [Agent runner](server/src/magnitude_subagent/agent_runner.py) | Configures SDK tools and policies, defines nested roles, and persists conversations. |
| [Model client](server/src/magnitude_subagent/magnitude_client.py) | Checks Magnitude reachability and discovers or loads models. |
| [Magnitude Chat](ui-src/src/MagnitudeChatPage.tsx) | React and Astryx MCP App. [Vite](ui-src/vite.config.ts) builds the single HTML file served by the MCP server. |

## Nested delegation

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
| `MAGNITUDE_MAX_IDLE_SECONDS` | `300` | Idle watchdog interval in seconds without a progress event. Set to `0` to disable. |

## MCP Tools

| Tool | Description |
|---|---|
| `magnitude_status` | Checks Magnitude reachability, `Ready` active model(s), installed catalog, and active `harness` / `skill_roots` |
| `magnitude_load_model` | Loads a specific Magnitude model by ID (blocked while a task is running) |
| `magnitude_invoke_subagent` | Runs a local Magnitude model as an Antigravity SDK subagent (`coding`/`readonly`/`chat`, optional `enable_subagents` & `max_subagent_depth`, hybrid sync/async) |
| `magnitude_send_message` | Resumes a persisted conversation by `conversation_id` (checks `model_mismatch`) |
| `magnitude_task_status` | Polls a running task with live `progress` (`phase`, `tool_calls`, `thought_preview`, `last_activity_seconds_ago`) |
| `magnitude_cancel_task` | Cancels an in-flight subagent task cleanly |
| `magnitude_ast_preview` | Searches inline Python source and optionally previews a literal replacement in memory |
| `magnitude_open_chat` | Opens the interactive **Magnitude Chat** MCP App UI (or returns structured transcript JSON in non-UI hosts) |

### Inline Python AST search and preview

`magnitude_ast_preview` accepts `source` (inline Python text) and `pattern` (an ast-grep Python pattern). Omit `replacement` for search only; supply a string for an in-memory preview. Replacement is literal: `$NAME` is not expanded, and an empty replacement deletes each matched span in the preview only. Match positions are zero-based, half-open Unicode code-point offsets into the original source. Parsing is tolerant: incomplete or malformed Python may still produce matches, and some malformed patterns are accepted by ast-grep. A preview is text, not a syntax-validation or execution check.

This tool does not open paths, traverse a workspace, run Python or a model, or write/apply changes. Limits: 8 KiB for source, 64 KiB for preview, 1 KiB for the pattern, 4 KiB for replacement (all UTF-8 bytes), and 100 matches. Oversized requests or results, rejected patterns, and overlapping preview edits return errors instead of partial output. Parsing runs synchronously in the MCP server process; these are size limits, not a runtime deadline or a sandbox.

### Opt-in JSON summaries

Call `magnitude_invoke_subagent` with `mode: "chat"` and `output_mode: "json_summary"` for a one-shot text completion without workspace, skills, MCP, shell, web, or child subagents. It sends a text-only request to the configured Magnitude inference endpoint instead of starting the SDK harness. A completed call or `magnitude_task_status` returns the original `text`, a separate `structured_output` of the form `{"summary": "…"}`, and `json_repaired`. It has no saved transcript or resumable conversation (`conversation_id` is empty). Default text mode and `magnitude_send_message` are unchanged.

The summary must be a nonblank string of at most 1,000 characters with no extra keys. Only one trailing comma before the root object's closing brace can be repaired, and only for model text of at most 4,096 characters. The HTTP response body is capped at 64 KiB. Tool calls, incomplete output, and invalid JSON are rejected without exposing raw output in errors. Transport failures return `structured_turn_failed`. This mode rejects endpoints with URL userinfo, queries, or fragments and is unavailable when an applicable environment/system proxy is configured, even if `NO_PROXY` is set.

The Magnitude CLI confirms that a model is Ready. If the CLI catalog is unavailable,
`magnitude_status` reports `model_readiness: "unknown"` and shows HTTP catalog entries
without selecting a default model. For a remote endpoint explicitly enabled with
`MAGNITUDE_ALLOW_REMOTE=1`, specify a model from its catalog and manage loading on
the remote host. The offline doctor checks the local installation and
does not contact inference. Selected external MCP servers run with their configured
authority. Only select servers you trust.

A saved conversation has a metadata JSON file, a transcript JSON file and optional
SDK SQLite trajectory files. The session list returns up to 50 entries. The task registry
keeps up to 100 finished entries by default. A server instance permits only one active
follow-up per conversation and rejects deletion of that conversation during the follow-up.

## Beta testing

Use the [beta quickstart](docs/beta/QUICKSTART.md) and a disposable fixture to test a client/model combination. The [benchmark protocol](docs/beta/BENCHMARK.md) describes how to compare direct and delegated work.

## Development & Testing

```bash
# Run the unit test suite
uv --directory server sync --dev
uv --directory server run pytest -v

# Rebuild the single-file Magnitude Chat UI
(cd ui-src && npm install && npm run build)

# Check the production MCP stdio contract
uv --directory server run python scripts/smoke_mcp_e2e.py

# Exercise inference and continuation with an already-ready local model
uv --directory server run python scripts/smoke_mcp_e2e.py --live
```

## License

MIT — see [LICENSE](LICENSE).


### RTK OSS output filtering

magnitude_rtk_filter runs the bundled official RTK v1.3.0 binary on supplied UTF-8 text with the fixed git-status filter. It does not execute or re-run commands, and it cannot recover raw output from the Antigravity SDK; automatic shell-output reduction is not enabled. The packaged binary is the verified Windows x64 artifact; other platforms return unavailable until their upstream artifacts and licenses are packaged and verified.

### Guidance JSON grammar validation

magnitude_validate_json_summary uses the official Guidance JSON-schema grammar matcher to validate inline summary text. This is post-generation validation only; it does not provide constrained decoding or establish backend grammar support.

### Optional typed documentation planner

Install the optional planner extra (`uv --directory server sync --locked --extra planner`) and call magnitude_plan_documentation to receive a Pydantic-AI validated documentation outline from an already Ready local Magnitude model. It has no tools and does not apply edits.

### BFCL offline fixture scorer

See [the isolated upstream evaluator](docs/bfcl-upstream-offline.md). It scores two fixed Python fixture IDs without model inference; it is not a full leaderboard benchmark.

### Integration inventory and offline probes

The Magnitude Chat Integrations panel reports artifact presence, unavailable components, offline-only probes, and blocked capabilities. It is read-only and does not claim live model health. See [integration scope and probes](docs/oss-integration-status.md).
