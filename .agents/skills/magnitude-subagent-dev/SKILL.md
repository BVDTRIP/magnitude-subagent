---
name: magnitude-subagent-dev
description: >-
  Repository-native development workflow for magnitude-subagent in Antigravity
  Remote Agents and local environments: Python uv MCP server TDD, offline doctor
  checks, Astryx UI single-file rebuild, and pre-PR security/privacy audit.
---

# `magnitude-subagent` Developer Workflow

Use this skill whenever developing, testing, or shipping changes inside the
`magnitude-subagent` repository (both in Antigravity Remote Agents cloud
environments and local checkouts).

## 1. Environment Bootstrap & Verification

Dependencies are pre-installed automatically in Remote Agents via
`.agents/environment.json`. To re-sync or verify manually:

```bash
uv --directory server sync --frozen --dev
uv --directory server run pytest -v -W error
uv --directory server run --no-sync magnitude-subagent doctor --offline --json
```

## 2. Astryx UI Rebuild (`ui-src/`)

When modifying `ui-src/src/MagnitudeChatPage.tsx` or any UI asset:

```bash
npm --prefix ui-src ci --no-audit --no-fund
npm --prefix ui-src run build
```

Confirm `server/src/magnitude_subagent/ui/chat.html` is updated and committed,
while `ui-src/node_modules/` and `ui-src/dist/` remain untracked.

## 3. Pre-PR Invariants Checklist

- **Zero stdout in MCP server**: all logs go to `stderr` or structured tool output.
- **Single UI entrypoint**: only `magnitude_open_chat` exposes `aux_pane`/`global`.
- **Read-only child subagents**: `researcher`/`reviewer` never escalate to `coder` or shell write.
- **Loopback-only default**: `MAGNITUDE_BASE_URL` rejects non-loopback hosts unless `MAGNITUDE_ALLOW_REMOTE=1`.
- **Cross-platform manifests**: no OS-specific paths, no secrets, no hardcoded home directories.
- **Pull Request flow**: branch from `main`, open PR, wait for all 4 CI checks (`Test (ubuntu-latest)`, `Test (macos-latest)`, `Test (windows-latest)`, `Privacy & Portability Audit`) before merging.
