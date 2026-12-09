# Magnitude Subagent — Security-First SDK Sandbox Gate Implementation Plan

> **For agentic workers:** execute via `superpowers:executing-plans` with TDD. Steps use checkbox tracking.

**Goal:** A coding task requesting `run_command` must not start model execution unless the Antigravity SDK explicitly reports `sandbox_status.available is True`.

**Architecture:** Keep `TaskManager` and the SDK as the current runner. In `run_agent_turn`, inspect the runtime sandbox status immediately after entering the Agent context and before `agent.chat`. Reject missing/unknown/unavailable status with a stable error; report `sandbox_active=True` only for positive SDK evidence. Do not alter shell availability defaults or non-shell modes.

**Tech Stack:** Python 3.11–3.13, installed `google-antigravity`, pytest + pytest-asyncio.

**Spec:** Approved V2 corrections (security-first gate, no false sandbox claim), repository `AGENTS.md` and `SECURITY.md`.

## Global Constraints

- `AgentRunRequest.allow_shell` remains false by default.
- No OS/global configuration changes, admin elevation, WHP enablement, reboot, new backend/service, or Microsandbox install in this tranche.
- No change to chat/read-only/coding-without-shell behavior.
- MCP stdio must emit no diagnostic to stdout.
- Never treat `RunCommandConfig(enable_sandbox=True)` as proof of isolation.
- Don’t persist transcript/session results for a run refused before `agent.chat`.
- Do not touch the `feat/agent-ergonomics-loop` worktree.

## Review Focus

1. Shell requested + `sandbox_status=None` → refusal before model call.
2. Shell requested + status lacks boolean `available` → refusal before model call.
3. Shell requested + `available=False` → refusal before model call.
4. Shell requested + `available=True` → one model call, `sandbox_active=True`.
5. Shell not requested / non-coding → no isolation gate; `sandbox_active=False`.

## Task: Fail closed on unconfirmed SDK sandbox

**Files:**
- Modify `server/src/magnitude_subagent/agent_runner.py`.
- Modify `server/tests/test_agent_runner.py`.

**Interfaces:**
- Preserve `AgentRunRequest`, `AgentRunResult.sandbox_active: bool`, and `build_agent_config(...) -> tuple[LocalOpenAIAgentConfig, bool]`.
- Introduce stable internal `SandboxUnavailableError` (or repository-consistent equivalent) with `.code == "sandbox_unavailable"`; do not expose exception text from SDK.
- Add helper `_require_sandbox_available(agent: Any, requested: bool) -> bool`: returns `False` when not requested; returns `True` only if `agent.sandbox_status.available is True`; raises the stable error otherwise.

- [ ] **Step 1: Add regression tests first**

  Extend/rework existing `test_run_agent_turn_reads_agent_sandbox_status` with local fake Agent and explicit `chat_calls` counter. Add cases for missing status, status object without `available`, false status and positive status. Add a no-shell case with missing status proving no gate.

  Assertions for each requested-but-unavailable case: error code equals `sandbox_unavailable`; `chat_calls == 0`; `SessionStore.list_sessions() == []`. Positive status: `chat_calls == 1`, returned `sandbox_active is True`, transcript turn has `sandbox_active is True`. No-shell: call proceeds with `sandbox_active is False`.

- [ ] **Step 2: Run focused tests and verify RED**

  Run from `server`: `uv run --no-sync pytest -q -W error tests/test_agent_runner.py -k 'sandbox'`.

  Expected: missing/unavailable cases fail because current runner calls the model before interpreting sandbox status (and/or incorrectly infers status after the turn); existing positive case may pass.

- [ ] **Step 3: Implement the pre-chat guard**

  In `run_agent_turn`, after `async with agent_factory(config=config) as agent` begins and before `response = await agent.chat(req.prompt)`, call `_require_sandbox_available(agent, sandbox_requested)`. Preserve the returned boolean as the only source of `sandbox_active`; remove the `sys.platform != "win32"` fallback. Raising within the async context must run SDK cleanup.

- [ ] **Step 4: Run focused tests and verify GREEN**

  Run: `uv run --no-sync pytest -q -W error tests/test_agent_runner.py -k 'sandbox'`.

  Expected: all sandbox-specific tests pass; refusal makes no model call and no session transcript.

- [ ] **Step 5: Run full repository verification**

  Run: `uv run --no-sync pytest -q -W error`.

  Expected: all existing and new tests pass, no warnings.

  Run: `uv run --no-sync magnitude-subagent doctor --offline --json`.

  Expected: valid JSON; doctor status `ok`; no inference request/network access.

- [ ] **Step 6: Review the patch and record outcome**

  Inspect every `run_agent_turn` caller and `sandbox_active` consumer (`main.py`, `task_manager.py`, `ui-src/src/chatState.ts`, `ui-src/src/MagnitudeChatPage.tsx`). Ensure the new refusal is translated by existing error handling, not leaked as an uncaught server failure; no-shell modes remain unchanged; no false-positive UI badge. Commit only the narrow files if checks pass.

## Rollback

Revert the isolated commit/PR or leave shell execution disabled (`allow_shell=False`). Do not restore the OS-specific sandbox heuristic. No data migration.

## Acceptance

- No model/tool execution when shell isolation was requested but SDK status is missing, malformed or unavailable.
- `sandbox_active=True` only from `available is True`.
- Existing no-shell and read-only flows unaffected.
- Focused and full unit tests plus offline doctor pass.
- This tranche does **not** claim Microsandbox integration or prove the SDK sandbox on Windows.
