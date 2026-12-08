# AGENTS.md — Repository Rules for `magnitude-subagent`

These rules apply to all AI agents and contributors working inside the `magnitude-subagent` repository (Antigravity, Codex, Claude Code, Cursor, OpenCode, Cline, or Cloud/Remote Environments).

## 1. Architecture & Core Invariants

- **MCP stdio invariant**: Never write logs, banners, or debug prints to `stdout` in MCP server code (`server/src/magnitude_subagent/`). All diagnostics must go to `stderr` or structured tool responses.
- **Cross-platform plugin manifests**: `hooks.json` and `mcp_config.json` must work identically on Linux, macOS, and Windows. Never hardcode OS-specific or machine-local paths (such as Windows `.venv` binary paths or absolute user home directories). Use `uv --directory server run ...`.
- **Single UI entrypoint**: Only `magnitude_open_chat` may declare `com.google.antigravity/ui.entrypoints` (`aux_pane`, `global`) so Antigravity does not show duplicate side-panel entries.
- **Read-only child subagent isolation**: Read-only roles (`researcher`, `reviewer`) must never gain write/shell privileges or delegate to `coder`. Always preserve `max_subagent_depth` clamping (`1..3`).
- **Anti-SSRF default**: `MAGNITUDE_BASE_URL` must remain restricted to loopback hosts (`127.0.0.1`, `localhost`, `::1`) unless the user explicitly sets `MAGNITUDE_ALLOW_REMOTE=1`.
- **Path traversal & destructive shell safety**: `SessionStore` must reject unsafe `conversation_id` values (`..`, `/`, `\`), and the shell denylist must fail closed across POSIX and Windows shells.

## 2. Verification & Testing Rules

Before opening a PR or claiming any change is complete, run and verify:

```bash
uv --directory server run pytest -v -W error
uv --directory server run --no-sync magnitude-subagent doctor --offline --json
```

- Treat all Python warnings as errors (`-W error`).
- Add or update unit tests in `server/tests/` for every bugfix or feature change.
- If modifying the Astryx UI in `ui-src/`, rebuild `server/src/magnitude_subagent/ui/chat.html` (`npm run build` inside `ui-src/`) and verify the bundle is committed without `ui-src/node_modules/`.

## 3. Privacy & Security Hygiene

- Never commit personal usernames, absolute home directories, machine-specific paths, API keys, OAuth tokens, `.env` files, or private certificates.
- Never weaken `.github/workflows/ci.yml` security checks or bypass branch protection on `main`.
- Follow [SECURITY.md](./SECURITY.md) for vulnerability handling and security boundaries.

## 4. Git & Pull Request Discipline

- Work on a dedicated feature/fix branch and merge into `main` via Pull Request after all CI checks (`Test (ubuntu-latest)`, `Test (macos-latest)`, `Test (windows-latest)`, `Privacy & Portability Audit`) pass.
- Never run destructive Git commands (`git reset --hard`, `git push --force` to `main`) without explicit user authorization.
- Keep commits small, focused, and easy to revert.

## 5. Environment Setup (Remote Agents & Local)

- **Automatic Cloud Bootstrap (`.agents/environment.json`)**: Every fresh Antigravity Remote Agents session runs `.agents/environment.json` to ensure `uv` is installed, sync locked Python dev dependencies (`uv --directory server sync --frozen --dev`), install `ui-src` dependencies (`npm --prefix ui-src ci --no-audit --no-fund`), and verify health with `magnitude-subagent doctor --offline --json`.
- **Skills & Plugins Visibility**:
  - **Local Antigravity environments** discover `.agents/skills.json` (`skills/`, `~/.gemini/config/skills`), `.agents/plugins.json` (`~/.gemini/config/plugins`), `.agents/skills/`, and `AGENTS.md`.
  - **Remote Agents (Cloud)** automatically load `AGENTS.md` and repository skills committed under `.agents/skills/` (including `.agents/skills/magnitude-subagent-dev/SKILL.md`). Local-only `~/.gemini/config/` directories are not mounted in cloud VMs; upload personal skills via **Customizations > Skills > + Add Skill** and add cloud plugins via **Customizations > Marketplace**.
- **Secrets**: Never hardcode credentials or API keys in `.agents/environment.json`. Use Antigravity **Network secrets** or **Environment variables** in Project Settings.
