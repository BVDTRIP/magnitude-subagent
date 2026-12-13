# REA-Verified Remediation & Policy-Hook Wiring Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Wire the shared policy decision contract and durable audit trail into `agent_runner.py` execution hooks, add deduplication fingerprinting to transcript import, and record REA static-audit evidence (`ev_00679b2d6218764312acb1ab507450c5d2ec987052e78cd626bb31719ce7c3e0`) in `docs/locally-uncensored/migration.md`.

**Architecture:** Keep `PolicyAuditStore` and `evaluate_tool_policy` in `server/src/magnitude_subagent/policy_audit.py` as the single invocation-policy contract, wire it into `run_agent_turn` in `agent_runner.py` without weakening existing SDK `policy.deny`/`workspace_only` caps, and add deterministic SHA-256 transcript fingerprinting to `session_export.py` (original MIT implementation inspired by upstream behavior in `src/lib/chat-import.ts`, zero AGPL code copied).

**Tech Stack:** Python 3.13, SQLite (`sqlite3`), Antigravity SDK, FastMCP, Pytest (`-W error`).

**Spec:** `docs/locally-uncensored/migration.md` and REA Evidence `ev_00679b2d6218764312acb1ab507450c5d2ec987052e78cd626bb31719ce7c3e0` (root SHA-256 `cd6de4e44a5e2d2f7508551c451b73efcde806c6fdd590c8e19378b50d5b350a`, 6 upstream modules, 0 parse failures).

## Global Constraints

- **MCP stdio invariant:** Never write logs or prints to `stdout` in `server/src/magnitude_subagent/`.
- **License boundary (ADR 001):** Preserve MIT license; implement behavior natively, never copy AGPL-3.0 code from `locally-uncensored`.
- **Read-only child isolation:** `researcher`/`reviewer` roles must never gain write/shell privileges; preserve `max_subagent_depth` clamping (`1..3`).
- **Verification gate:** Every task must pass `uv --directory server run pytest -v -W error --basetemp="<dedicated_dir>"` and `uv --directory server run --no-sync magnitude-subagent doctor --offline --json`.
- **Worktree isolation:** Commit only on `feat/locally-uncensored-migration` in `C:\Users\BVD\.codex\worktrees\locally-uncensored-migration\magnitude-subagent`; never push or merge without explicit authorization.

## Review Focus

1. **Tool result with missing `name` or `args`:** `observe_tool_result` must not crash when `ToolResult` omits tool name or arguments; record `"unknown"` safely.
2. **Audit store write failure during agent turn:** Must not swallow existing SDK tool-denial errors or corrupt session transcripts.
3. **Duplicate transcript import:** Re-importing identical user/assistant messages must be detectable via deterministic `transcript_fingerprint(turns)` regardless of whitespace-only differences in metadata.
4. **Cross-mode denial equivalence:** `run_command` in `readonly` or `chat` mode must produce `deny_shell_disabled` consistently across `evaluate_tool_policy` and `agent_runner.py`.
5. **No unverified parity claims:** `docs/locally-uncensored/migration.md` must record REA Evidence ID `ev_00679b2d6218764312acb1ab507450c5d2ec987052e78cd626bb31719ce7c3e0` and explicitly keep open gaps (live persona resolution, semantic memory, media attachments, interactive host).

---

### Task 1: Wire `PolicyAuditStore` into `run_agent_turn` in `agent_runner.py`

**Files:**
- Modify: `server/src/magnitude_subagent/agent_runner.py:693-745`
- Modify: `server/src/magnitude_subagent/main.py:98-103`
- Test: `server/tests/test_policy_audit.py`

**Interfaces:**
- Consumes: `evaluate_tool_policy`, `PolicyAuditStore` from `magnitude_subagent.policy_audit`.
- Produces: Optional `policy_audit: PolicyAuditStore | None = None` parameter on `run_agent_turn(...)`.

- [ ] **Step 1: Write the failing test in `server/tests/test_policy_audit.py`**

```python
async def test_run_agent_turn_records_policy_audit_event(tmp_path: Path) -> None:
    # Verify run_agent_turn accepts policy_audit=PolicyAuditStore(...) and records
    # a durable audit event when a tool call result is observed.
    ...
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv --directory server run pytest -v -W error tests/test_policy_audit.py -k test_run_agent_turn_records_policy_audit_event`  
Expected: FAIL (`TypeError: run_agent_turn() got an unexpected keyword argument 'policy_audit'`).

- [ ] **Step 3: Add `policy_audit: PolicyAuditStore | None = None` to `run_agent_turn` and pass it from `main.py`**

In `agent_runner.py`: accept `policy_audit: PolicyAuditStore | None = None` in `run_agent_turn`, evaluate and record each observed tool call in `observe_tool_result` (defaulting missing tool name to `"unknown"`). In `main.py`: pass `policy_audit=policy_audit` in `_default_runner`.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv --directory server run pytest -v -W error tests/test_policy_audit.py`  
Expected: PASS (4 passed).

- [ ] **Step 5: Commit**

```bash
git add server/src/magnitude_subagent/agent_runner.py server/src/magnitude_subagent/main.py server/tests/test_policy_audit.py
git commit -m "feat(policy): record durable policy audit events during agent turns"
```

---

### Task 2: Add deterministic `transcript_fingerprint` to `session_export.py`

**Files:**
- Modify: `server/src/magnitude_subagent/session_export.py`
- Test: `server/tests/test_policy_audit.py` (or `server/tests/test_session_export.py`)

**Interfaces:**
- Produces: `transcript_fingerprint(turns: list[dict[str, str]]) -> str` returning a 64-char lowercase hex SHA-256 digest of normalized `(role, content)` pairs.

- [ ] **Step 1: Write the failing test**

```python
def test_transcript_fingerprint_is_deterministic_and_ignores_extra_keys() -> None:
    a = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]
    b = [{"role": "user", "content": "hi", "extra": "ignored"}, {"role": "assistant", "content": "hello"}]
    assert len(transcript_fingerprint(a)) == 64
    assert transcript_fingerprint(a) == transcript_fingerprint(b)
    assert transcript_fingerprint(a) != transcript_fingerprint(list(reversed(a)))
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv --directory server run pytest -v -W error -k test_transcript_fingerprint`  
Expected: FAIL (`ImportError: cannot import name 'transcript_fingerprint'`).

- [ ] **Step 3: Implement `transcript_fingerprint(turns: list[dict[str, str]]) -> str` in `session_export.py`**

Use `hashlib.sha256` over canonical JSON (`json.dumps([[t["role"], t["content"]] for t in turns], ensure_ascii=False, separators=(",", ":"))`).

- [ ] **Step 4: Run test to verify it passes**

Run: `uv --directory server run pytest -v -W error -k test_transcript_fingerprint`  
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add server/src/magnitude_subagent/session_export.py server/tests/
git commit -m "feat(export): add deterministic transcript_fingerprint for import deduplication"
```

---

### Task 3: Record REA Static Audit Evidence in `docs/locally-uncensored/migration.md`

**Files:**
- Modify: `docs/locally-uncensored/migration.md`

**Interfaces:**
- Documents REA Evidence `ev_00679b2d6218764312acb1ab507450c5d2ec987052e78cd626bb31719ce7c3e0` (6 modules, 0 parse failures) and the exact per-slice parity gaps vs. completed Magnitude slices.

- [ ] **Step 1: Update `docs/locally-uncensored/migration.md` with the REA audit section**
- [ ] **Step 2: Run full verification suite**

Run:
- `uv --directory server run pytest -v -W error --basetemp="<dedicated_dir>"`
- `uv --directory server run --no-sync magnitude-subagent doctor --offline --json`
- `git diff --check`

Expected: 0 failures, `"status": "ok"`, clean diff check.

- [ ] **Step 3: Commit**

```bash
git add docs/locally-uncensored/migration.md
git commit -m "docs(migration): record REA static audit evidence and per-slice parity gaps"
```
