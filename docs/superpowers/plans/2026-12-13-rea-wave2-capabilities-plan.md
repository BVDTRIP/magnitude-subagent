# REA Wave 2 — Transferable Capabilities Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Port the four highest-value remaining transferable capabilities identified by full-codebase REA analysis of Locally Uncensored (`2,018` files, `0` parse failures) into `magnitude-subagent` as small, MIT-native, testable vertical slices: hybrid workspace memory, per-persona sampling hints, staged workspace changes with stale-file protection, and declarative workflow presets over existing `agent_runner`/`deepagents`/`mcp-agent` runtimes.

**Architecture:** Build strictly on Magnitude's existing SQLite stores (`ProjectMemory`, `PersonaStore`, `PolicyAuditStore`), `TaskManager`, and MCP stdio contract. Apply SCAMPER/First Principles to eliminate desktop/Tauri/mobile/ComfyUI bloat and reuse our active `deepagents` (0.7.47) and `mcp-agent` (0.2.6) runtimes instead of duplicating a generic `WorkflowEngine`.

**Tech Stack:** Python 3.13, SQLite (`sqlite3`), `difflib`, `hashlib`, FastMCP, Pytest (`-W error`).

**Spec:** `docs/locally-uncensored/migration.md` + full-codebase REA Evidence (`ev_968698f4...`, `ev_f065f477...`, `ev_a1f24cdc...`, `ev_694852a5...`, `ev_f0105c6a...`, `ev_697432bd...`, `ev_53dc54bc...`).

## Global Constraints

- **MCP stdio invariant:** Zero writes to `stdout` in `server/src/magnitude_subagent/`.
- **License boundary (ADR 001):** 100% original MIT code; zero AGPL-3.0 code copied from `locally-uncensored`.
- **Fail-closed safety:** `staged_changes.py` must reject path traversal (`..`), paths outside the declared workspace, and stale files whose SHA-256 changed between staging and apply.
- **Backward compatibility:** Existing SQLite schemas (`personas.sqlite3`, `project-memory.sqlite3`) must auto-migrate via `ALTER TABLE ... ADD COLUMN` without breaking existing rows.
- **Verification gate:** Every task must pass `uv --directory server run pytest -v -W error --basetemp="<dir>"`, `uv --directory server run --no-sync magnitude-subagent doctor --offline --json`, and `git diff --check`.

## Review Focus

1. **Stale-file conflict on apply:** If a workspace file is modified on disk between `stage_change` and `apply_staged_change`, apply MUST fail closed with `"stale_file"` and leave disk untouched.
2. **Workspace escape on staging:** Staging a relative `../outside.txt` or an absolute path outside `workspace` MUST fail closed before reading or writing.
3. **Persona DB schema upgrade:** Opening an existing `personas.sqlite3` created before Wave 2 must transparently add nullable `temperature` / `top_p` columns without losing saved personas.
4. **Memory workspace isolation:** Enhanced BM25/token-overlap + provenance scoring must never return memories from another workspace.
5. **MCP wire contract parity:** Any new MCP tool added in `main.py` must be registered in `server/scripts/smoke_mcp_e2e.py` (`TOOL_META`) and `server/tests/test_mcp_server.py`.

---

### Task 1: Staged Workspace Changes with Stale-File Protection (`CH-01` + `PE-01`)

**Files:**
- Create: `server/src/magnitude_subagent/staged_changes.py`
- Modify: `server/src/magnitude_subagent/main.py`
- Modify: `server/scripts/smoke_mcp_e2e.py`
- Test: `server/tests/test_staged_changes.py`

**Interfaces:**
- Produces: `StagedChangeStore` (`stage(workspace, rel_path, new_content) -> dict` with unified diff + `base_sha256`, `apply(change_id) -> dict` with stale-hash check + rollback backup, `discard(change_id) -> bool`, `list(workspace=None) -> list[dict]`) and MCP tools `magnitude_stage_change`, `magnitude_apply_staged_change`, `magnitude_discard_staged_change`.

- [ ] **Step 1: Write failing tests in `server/tests/test_staged_changes.py`** covering stage+diff, apply, stale-file conflict rejection, path-traversal rejection, and discard.
- [ ] **Step 2: Run pytest to confirm RED.**
- [ ] **Step 3: Implement `staged_changes.py` and wire MCP tools in `main.py` + `smoke_mcp_e2e.py` (recording `PolicyAuditStore` events on apply/discard).**
- [ ] **Step 4: Run `uv --directory server run pytest -v -W error` to confirm GREEN.**
- [ ] **Step 5: Commit `feat(changes): add staged workspace changes with diff preview and stale-file guard`.**

---

### Task 2: Per-Persona Sampling Hints & Auto-Migration (`PR-01`)

**Files:**
- Modify: `server/src/magnitude_subagent/personas.py`
- Modify: `server/src/magnitude_subagent/main.py`
- Test: `server/tests/test_mcp_server.py`

**Interfaces:**
- Produces: Optional `temperature: float | None = None` (`0.0..2.0`) and `top_p: float | None = None` (`0.0..1.0`) fields on `PersonaStore.save(...)` / `get(...)` / `list(...)`, with automatic SQLite `ALTER TABLE` migration for existing databases.

- [ ] **Step 1: Write failing tests for saving/loading `temperature`/`top_p`, out-of-range validation, and legacy DB migration.**
- [ ] **Step 2: Run pytest to confirm RED.**
- [ ] **Step 3: Implement nullable columns + range validation in `personas.py` and expose optional params on `magnitude_save_persona`.**
- [ ] **Step 4: Run `uv --directory server run pytest -v -W error` to confirm GREEN.**
- [ ] **Step 5: Commit `feat(personas): add bounded temperature and top_p sampling hints with schema migration`.**

---

### Task 3: Enhanced Workspace Memory Provenance & BM25-Style Ranking (`ME-01`)

**Files:**
- Modify: `server/src/magnitude_subagent/project_memory.py`
- Test: `server/tests/test_mcp_server.py`

**Interfaces:**
- Produces: Optional `source_conversation_id: str | None = None` provenance column on `ProjectMemory.save(...)` (auto-migrated) and improved term-frequency / inverse-document-frequency lexical scoring in `ProjectMemory.search(...)` while preserving strict workspace isolation.

- [ ] **Step 1: Write failing tests for provenance persistence, legacy DB migration, and IDF-weighted ranking preferring rare exact terms over common stopwords.**
- [ ] **Step 2: Run pytest to confirm RED.**
- [ ] **Step 3: Implement provenance column + TF-IDF ranking in `project_memory.py`.**
- [ ] **Step 4: Run `uv --directory server run pytest -v -W error` to confirm GREEN.**
- [ ] **Step 5: Commit `feat(memory): add conversation provenance and TF-IDF ranking to workspace memory`.**

---

### Task 4: Declarative Workflow Presets over Existing Runtimes (`WF-01`)

**Files:**
- Create: `server/src/magnitude_subagent/workflow_presets.py`
- Modify: `server/src/magnitude_subagent/main.py`
- Modify: `server/scripts/smoke_mcp_e2e.py`
- Test: `server/tests/test_workflow_presets.py`

**Interfaces:**
- Produces: `WorkflowPresetStore` (`save`, `list`, `get`, `delete`) storing bounded declarative presets (`name`, `engine: "agent" | "deepagents" | "mcp_agent"`, `mode`, `persona_id`, `prompt_template`, `max_model_calls`) and read/write MCP tools `magnitude_save_workflow_preset`, `magnitude_list_workflow_presets`, `magnitude_delete_workflow_preset`.

- [ ] **Step 1: Write failing tests in `server/tests/test_workflow_presets.py` for CRUD, engine/mode validation, and persistence across store instances.**
- [ ] **Step 2: Run pytest to confirm RED.**
- [ ] **Step 3: Implement `workflow_presets.py` and wire MCP tools in `main.py` + `smoke_mcp_e2e.py`.**
- [ ] **Step 4: Run full `pytest -v -W error`, `doctor --offline --json`, and `git diff --check`.**
- [ ] **Step 5: Commit `feat(workflows): add declarative SQLite workflow presets over existing runtimes`.**
