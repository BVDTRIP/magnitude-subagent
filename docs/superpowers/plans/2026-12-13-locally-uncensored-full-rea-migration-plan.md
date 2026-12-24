# Locally Uncensored Full-REA Capability Migration Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver the remaining transferable, MIT-compatible capabilities from `PurpleDoubleD/locally-uncensored` (`4e7bcf137af45132838fc7f8c45cb3e6714ea55e`) into `magnitude-subagent` using full-codebase REA evidence (2,018 production JS/TS/TSX files, 0 parse failures, 1,803,869 AST nodes, 49,187 findings) while explicitly excluding non-transferable Tauri/mobile/media host surfaces.

**Architecture:** Reuse Magnitude's existing Python MCP server, `AgentRunner`, `SessionStore`, `PolicyAuditStore`, `ProjectMemory`, `PersonaStore`, `deepagents` (0.7.47), `mcp-agent` (0.2.6), and bundled Astryx React UI. Every capability is implemented natively under MIT from behavior-level specs derived from REA static evidence; zero AGPL-3.0 code is copied.

**Tech Stack:** Python 3.13, SQLite, FastMCP, Antigravity SDK, React/TypeScript (Astryx UI), Pytest (`-W error`), Vitest.

**Spec:** `docs/locally-uncensored/migration.md` and full-codebase REA Evidence:
- `src/stores` (77 files, 0 fail, 85,673 AST, 1,549 findings): `ev_968698f4752e8c793269bac5d73167197c9b1684a43533a6719b58d79aa93f56`
- `src/api` (180 files, 0 fail, 271,794 AST, 5,465 findings): `ev_f065f47792b74cc2182654fd05ee8f37d3fada7d9fc6cf7305cf4debb2fb0672`
- `src/hooks` (58 files, 0 fail, 96,634 AST, 3,060 findings): `ev_a1f24cdce76b47bbf038f8fe2d51842756377bc2d7870c193b7c886a388e1882`
- `src/types` (17 files, 0 fail, 5,544 AST, 191 findings): `ev_694852a51f143ed0ccfd8ab5d1b4ea42c87efc34e9fe22ac865060ce9f580cb2`
- `src/lib` (728 files, 0 fail, 429,045 AST, 9,185 findings): `ev_f0105c6af0a34e0795e76d891e0612c59a1244f690e3f728def102d35df0240a`
- `src/components` (425 files, 0 fail, 457,815 AST, 14,941 findings): `ev_697432bd6156f70a5fb4e36af2fb11276e4f4d18e3fb796b1b459e8ff5893922`
- `src/mobile` (533 files, 0 fail, 457,364 AST, 14,796 findings): `ev_53dc54bc414cf11cd2b920146b0cd3ab8b75fc8fd5a126a5bedc7bd12e3a929b`

## Global Constraints

- **MCP stdio invariant:** Never write logs or prints to `stdout` in `server/src/magnitude_subagent/`.
- **License boundary (ADR 001):** Preserve MIT license; zero AGPL-3.0 code copied from `locally-uncensored`.
- **Non-transferable exclusions (NOT_APPLICABLE):** `src/mobile` (533 files), `src-tauri/src/` (229 Rust native host files), ComfyUI/MLX/CUDA media generation & voice pipelines (`MM-03..07`, `RS-05..07`).
- **Verification gate:** Every task must pass `uv --directory server run pytest -v -W error --basetemp="<dir>"`, `uv --directory server run --no-sync magnitude-subagent doctor --offline --json`, and (when touching UI) `npm --prefix ui-src test -- --run`, `typecheck`, `build`, `astryx doctor`.
- **Worktree isolation:** Work on `feat/locally-uncensored-migration`; never push or merge without explicit user authorization.

## Review Focus

1. **Duplicate import classification:** Re-importing an identical conversation must return `status: "duplicate"` (or skip/separate explicitly) using `transcript_fingerprint` without silently creating duplicates.
2. **Deleted persona fallback:** Resuming a conversation whose `persona_id` was deleted must fall back cleanly to the stored `system_instructions` snapshot instead of raising `unknown_persona`.
3. **Approval-level fail-closed:** Any tool classified as `ask` without explicit caller approval must be denied with zero side effects and recorded in `PolicyAuditStore`.
4. **Memory retrieval stability:** Hybrid/enhanced lexical+token retrieval must remain workspace-scoped and never leak memories across workspaces.
5. **No unverified live claims:** Interactive MCP host behavior and real-model parity remain explicitly separated from unit/integration verification.

---

### Task 1: Import Deduplication Using `transcript_fingerprint` (RS-04)

**Files:**
- Modify: `server/src/magnitude_subagent/agent_runner.py` (`SessionStore.import_transcript`)
- Modify: `server/src/magnitude_subagent/main.py` (`magnitude_import_conversation`)
- Test: `server/tests/test_session_export.py`

**Interfaces:**
- Consumes: `transcript_fingerprint(turns)` from `magnitude_subagent.session_export`.
- Produces: Deduplication metadata (`fingerprint`) stored in imported session metadata and `skipped_duplicates` count in `magnitude_import_conversation` response.

- [ ] **Step 1: Write failing test for duplicate transcript detection in `server/tests/test_session_export.py`**
- [ ] **Step 2: Run pytest to confirm failure**
- [ ] **Step 3: Persist `fingerprint` in `SessionStore.import_transcript` and skip/report duplicates in `magnitude_import_conversation`**
- [ ] **Step 4: Run pytest (`-W error`) to confirm pass**
- [ ] **Step 5: Commit `feat(export): deduplicate imported transcripts via transcript_fingerprint`**

---

### Task 2: Live Persona Resolution with Deleted-Persona Fallback (PR-01)

**Files:**
- Modify: `server/src/magnitude_subagent/personas.py`
- Modify: `server/src/magnitude_subagent/main.py`
- Test: `server/tests/test_mcp_server.py`

**Interfaces:**
- Produces: `resolve_persona_instructions(persona_store, persona_id, fallback_instructions)` returning `(instructions, source)` where `source` is `"live" | "fallback" | "none"`.

- [ ] **Step 1: Write failing test verifying live resolution and fallback when a custom persona is deleted**
- [ ] **Step 2: Run pytest to confirm failure**
- [ ] **Step 3: Implement `resolve_persona_instructions` and wire it into session resume**
- [ ] **Step 4: Run pytest (`-W error`) to confirm pass**
- [ ] **Step 5: Commit `feat(personas): add live persona resolution with deleted-persona fallback`**

---

### Task 3: Three-Level Policy Contract (`allow` / `ask` / `deny`) in `policy_audit.py` (PE-01)

**Files:**
- Modify: `server/src/magnitude_subagent/policy_audit.py`
- Test: `server/tests/test_policy_audit.py`

**Interfaces:**
- Produces: `PermissionLevel = Literal["allow", "ask", "deny"]` and `resolve_permission_level(tool_name, args, *, mode, allow_shell, allow_web)` aligned with `agent-approval-policy.ts` behavior (read-only workspace tools -> `allow` in readonly/coding; write/shell tools -> `ask` unless explicitly pre-approved; disallowed mode/destructive -> `deny`).

- [ ] **Step 1: Write failing tests for `resolve_permission_level` across `chat`, `readonly`, and `coding` modes**
- [ ] **Step 2: Run pytest to confirm failure**
- [ ] **Step 3: Implement `resolve_permission_level` in `policy_audit.py`**
- [ ] **Step 4: Run pytest (`-W error`) to confirm pass**
- [ ] **Step 5: Commit `feat(policy): add allow/ask/deny permission level contract`**

---

### Task 4: Reconcile Full-Codebase REA Evidence in `docs/locally-uncensored/migration.md`

**Files:**
- Modify: `docs/locally-uncensored/migration.md`

- [ ] **Step 1: Record all 7 partition REA Evidence IDs (2,018 files, 0 parse failures) and explicit `NOT_APPLICABLE` scope for `src/mobile` and `src-tauri/src/`**
- [ ] **Step 2: Run full Python + UI verification suites and `git diff --check`**
- [ ] **Step 3: Commit `docs(migration): record full-codebase REA evidence across all 7 partitions`**
