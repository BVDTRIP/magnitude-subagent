# Ponytail Audit Fixes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix the 7 concrete bugs, data-loss risks, and duplication findings uncovered by the 2026-12-28 `ponytail-audit` pass on `magnitude-subagent` without changing unrelated behavior.

**Architecture:** All changes are small, surgical fixes inside existing Python modules (`policy_audit.py`, `agent_runner.py`, `integrations.py`, `main.py`) with focused pytest regression tests in `server/tests/`. No new dependencies, tables, or architectural layers are added.

**Tech Stack:** Python 3.11–3.13, `pytest` / `pytest-asyncio`, `sqlite3`, `google-antigravity` SDK (`types.BuiltinTools`), `uv`.

**Spec:** Inline findings from the 2026-12-28 `/ponytail-audit` report on `main` (`a4548fe`).

## Global Constraints

- MCP stdio invariant: never write logs, banners, or debug prints to `stdout` in `server/src/magnitude_subagent/`.
- All Python tests must pass with warnings as errors: `uv --directory server run pytest -v -W error`.
- Offline doctor must pass: `uv --directory server run --no-sync magnitude-subagent doctor --offline --json`.
- No new dependencies, OS-specific paths, or personal paths.
- Keep existing `policy_audit.py` tool-name compatibility aliases (`write_file`, `list_dir`, etc.) so existing tests and callers do not break.

## Review Focus

1. `SessionStore.append_turn` with a corrupt (invalid JSON or non-list) `.transcript.json`: must raise `ValueError` instead of silently overwriting the file with a single turn.
2. `SessionStore.append_turn` when `.transcript.json` does not exist yet: must still create the file with `[entry]`.
3. `evaluate_tool_policy` in `readonly` mode for SDK tool names `list_directory`, `search_directory`, `find_file`, `create_file`: read tools must return `allow`/`allow_mode_cap`, and `create_file` must return `deny`/`deny_readonly_mode`.
4. `magnitude_ui_delete_session` with traversal IDs (`"../evil"`, `"a/b"`, `""`): must return `{"status": "error", "error": "invalid_conversation", ...}` instead of raising an unhandled `ValueError`.
5. `policy_audit.record` failing with `sqlite3.Error` during `run_agent_turn` or after `staged_changes.apply` / `staged_changes.discard`: must not abort an already-succeeded turn or disk write.

---

### Task 1: Align `policy_audit.py` tool sets with real `BuiltinTools` values

**Files:**
- Modify: `server/src/magnitude_subagent/policy_audit.py:16-21`
- Test: `server/tests/test_policy_audit.py`

**Interfaces:**
- Consumes: `google.antigravity.types.BuiltinTools` enum values (`list_directory`, `search_directory`, `find_file`, `view_file`, `create_file`, `edit_file`, `run_command`, `search_web`, `read_url_content`, `finish`, `invoke_subagent`).
- Produces: existing `evaluate_tool_policy(...) -> PolicyDecision` and `resolve_permission_level(...) -> PermissionLevel` with accurate classifications for SDK tool names.

- [ ] **Step 1: Write the failing tests in `server/tests/test_policy_audit.py`**

```python
def test_evaluate_tool_policy_matches_sdk_builtin_tool_names() -> None:
    for read_tool in ("list_directory", "search_directory", "find_file", "view_file"):
        decision = evaluate_tool_policy(read_tool, mode="readonly")
        assert decision.decision == "allow"
        assert decision.rule == "allow_mode_cap"
        assert resolve_permission_level(read_tool, decision) == "allow"

    create_ro = evaluate_tool_policy("create_file", mode="readonly")
    assert create_ro.decision == "deny"
    assert create_ro.rule == "deny_readonly_mode"

    create_coding = evaluate_tool_policy("create_file", mode="coding")
    assert create_coding.decision == "allow"
    assert create_coding.rule == "allow_mode_cap"
    assert resolve_permission_level("create_file", create_coding) == "ask"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv --directory server run --no-sync pytest tests/test_policy_audit.py::test_evaluate_tool_policy_matches_sdk_builtin_tool_names -v`
Expected: FAIL (`list_directory` returns `deny`/`deny_unknown_tool` in `readonly` mode, `create_file` returns `deny_unknown_tool`).

- [ ] **Step 3: Update `_WRITE_TOOLS` and `_READ_TOOLS` in `server/src/magnitude_subagent/policy_audit.py`**

Add `"create_file"` to `_WRITE_TOOLS`, and add `"list_directory"`, `"search_directory"`, `"find_file"` to `_READ_TOOLS`. Keep all existing entries in both frozensets so existing tests and non-SDK aliases keep working.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv --directory server run --no-sync pytest tests/test_policy_audit.py -v -W error`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add server/src/magnitude_subagent/policy_audit.py server/tests/test_policy_audit.py
git commit -m "fix(policy): include SDK BuiltinTools names in policy audit sets"
```

---

### Task 2: Prevent `SessionStore.append_turn` from overwriting corrupt transcripts

**Files:**
- Modify: `server/src/magnitude_subagent/agent_runner.py:175-193`
- Test: `server/tests/test_agent_runner.py`

**Interfaces:**
- Consumes: `SessionStore.load_transcript(self, conversation_id: str, *, strict: bool = False) -> list[dict[str, Any]]`.
- Produces: `SessionStore.append_turn(self, conversation_id: str, turn: dict[str, Any]) -> None` raises `ValueError` or `OSError` when an existing transcript file cannot be parsed instead of replacing it with `[entry]`.

- [ ] **Step 1: Write the failing tests in `server/tests/test_agent_runner.py`**

```python
def test_append_turn_preserves_corrupt_transcript_instead_of_overwriting(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    store.save_metadata("conv-corrupt", {"model": "m"})
    transcript_path = tmp_path / "conv-corrupt.transcript.json"
    transcript_path.write_text("{not valid json", encoding="utf-8")

    with pytest.raises(ValueError):
        store.append_turn("conv-corrupt", {"prompt": "new", "text": "reply"})

    assert transcript_path.read_text(encoding="utf-8") == "{not valid json"


def test_append_turn_creates_new_transcript_when_missing(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    store.append_turn("conv-new", {"prompt": "hi", "text": "hello"})
    turns = store.load_transcript("conv-new", strict=True)
    assert len(turns) == 1
    assert turns[0]["prompt"] == "hi"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv --directory server run --no-sync pytest tests/test_agent_runner.py::test_append_turn_preserves_corrupt_transcript_instead_of_overwriting -v`
Expected: FAIL (did not raise `ValueError`, overwrote file).

- [ ] **Step 3: Change `append_turn` in `server/src/magnitude_subagent/agent_runner.py` to call `self.load_transcript(conversation_id, strict=True)`**

One-line change at line 177: `turns = self.load_transcript(conversation_id, strict=True)`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv --directory server run --no-sync pytest tests/test_agent_runner.py -v -W error`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add server/src/magnitude_subagent/agent_runner.py server/tests/test_agent_runner.py
git commit -m "fix(sessions): fail closed instead of overwriting corrupt transcripts"
```

---

### Task 3: Guard `policy_audit` SQLite failures so audit hiccups do not break live operations

**Files:**
- Modify: `server/src/magnitude_subagent/main.py:609-695`
- Modify: `server/src/magnitude_subagent/agent_runner.py:780-795`
- Test: `server/tests/test_policy_audit.py`
- Test: `server/tests/test_staged_changes.py`

**Interfaces:**
- Consumes: `PolicyAuditStore.record(decision, conversation_id=...)` and `PolicyAuditStore.list_events(conversation_id=..., limit=...)`.
- Produces:
  - `magnitude_list_policy_audit` returns `_error_payload("policy_audit_unavailable", ...)` on `sqlite3.Error`.
  - `magnitude_apply_staged_change` and `magnitude_discard_staged_change` log to `stderr` and still return the real disk/DB result if post-mutation `policy_audit.record` raises `sqlite3.Error`.
  - `run_agent_turn`'s `observe_tool_result` logs to `stderr` and completes the turn if `policy_audit.record` raises `sqlite3.Error`.

- [ ] **Step 1: Write the failing tests**

In `server/tests/test_policy_audit.py`:
```python
async def test_run_agent_turn_survives_policy_audit_sqlite_error(tmp_path: Path, monkeypatch) -> None:
    audit = PolicyAuditStore(tmp_path / "policy_audit.sqlite3")

    def boom(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(audit, "record", boom)
    store = SessionStore(tmp_path / "sessions")
    req = AgentRunRequest(prompt="hi", model="m", base_url="http://127.0.0.1:10100/inference/v1", mode="chat")
    result = await run_agent_turn(req, store, agent_factory=FakeAgent, policy_audit=audit)
    assert result.text
```
(Reuse the existing `FakeAgent` fixture helper in `server/tests/test_policy_audit.py`.)

In `server/tests/test_staged_changes.py`:
```python
async def test_list_policy_audit_returns_error_payload_on_sqlite_error(tmp_path: Path, monkeypatch) -> None:
    store = SessionStore(tmp_path)
    server = create_server(session_store=store)
    monkeypatch.setattr(
        PolicyAuditStore,
        "list_events",
        lambda *_a, **_kw: (_ for _ in ()).throw(sqlite3.OperationalError("locked")),
    )
    payload = _extract_payload(await server.call_tool("magnitude_list_policy_audit", {"limit": 5}))
    assert payload["status"] == "error"
    assert payload["error"] == "policy_audit_unavailable"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv --directory server run --no-sync pytest tests/test_policy_audit.py::test_run_agent_turn_survives_policy_audit_sqlite_error tests/test_staged_changes.py::test_list_policy_audit_returns_error_payload_on_sqlite_error -v`
Expected: FAIL with unhandled `sqlite3.OperationalError`.

- [ ] **Step 3: Wrap `policy_audit` calls in `try ... except sqlite3.Error:`**

- In `main.py` (`magnitude_list_policy_audit`): return `_error_payload("policy_audit_unavailable", "The policy audit database is unavailable.")`.
- In `main.py` (`magnitude_apply_staged_change`, `magnitude_discard_staged_change`): add a local helper `_record_audit_safe(decision, conversation_id)` that calls `policy_audit.record(...)` and logs `sqlite3.Error` via `logging.getLogger(__name__).warning(...)`.
- In `agent_runner.py` (`observe_tool_result`): wrap `policy_audit.record(...)` in `try ... except sqlite3.Error:` and log a warning via `logging.getLogger(__name__).warning(...)`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv --directory server run --no-sync pytest tests/test_policy_audit.py tests/test_staged_changes.py -v -W error`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add server/src/magnitude_subagent/main.py server/src/magnitude_subagent/agent_runner.py server/tests/test_policy_audit.py server/tests/test_staged_changes.py
git commit -m "fix(audit): handle sqlite3 errors without breaking tool execution"
```

---

### Task 4: Fix `pydantic-ai-slim` version mismatch in `integrations.py`

**Files:**
- Modify: `server/src/magnitude_subagent/integrations.py:55`
- Test: `server/tests/test_integrations.py`

**Interfaces:**
- Consumes: `server/pyproject.toml` optional dependency pin `pydantic-ai-slim[openai]==2.81.0`.
- Produces: `integration_inventory()` reports `"version": "2.81.0"` and checks `{"pydantic-ai-slim": "2.81.0"}`.

- [ ] **Step 1: Write the failing test in `server/tests/test_integrations.py`**

```python
def test_pydantic_ai_inventory_matches_pyproject_pin() -> None:
    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    planner_deps = data["project"]["optional-dependencies"]["planner"]
    pinned = next(d for d in planner_deps if d.startswith("pydantic-ai-slim"))
    expected_version = pinned.split("==", 1)[1]

    items = {item["id"]: item for item in integration_inventory()}
    assert items["pydantic-ai"]["version"] == expected_version
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv --directory server run --no-sync pytest tests/test_integrations.py::test_pydantic_ai_inventory_matches_pyproject_pin -v`
Expected: FAIL (`'2.80.0' != '2.81.0'`).

- [ ] **Step 3: Update line 55 in `server/src/magnitude_subagent/integrations.py`**

Change `"2.80.0"` to `"2.81.0"` in both the display version and the package dict.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv --directory server run --no-sync pytest tests/test_integrations.py -v -W error`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add server/src/magnitude_subagent/integrations.py server/tests/test_integrations.py
git commit -m "fix(integrations): align pydantic-ai-slim version with pyproject.toml"
```

---

### Task 5: Validate `conversation_id` in `magnitude_ui_delete_session` and bound `wait_seconds`

**Files:**
- Modify: `server/src/magnitude_subagent/main.py:347-356`, `733-745`, `995-1005`, `1127-1130`
- Test: `server/tests/test_mcp_server.py`

**Interfaces:**
- Consumes: `SessionStore.delete_session(conversation_id)` (raises `ValueError` on unsafe IDs).
- Produces:
  - `magnitude_ui_delete_session` returns `_error_payload("invalid_conversation", str(exc))` on `ValueError`.
  - `magnitude_invoke_subagent`, `magnitude_send_message`, and `magnitude_task_status` reject negative or overly large `wait_seconds` with `_error_payload("invalid_request", ...)` (`0 <= wait_seconds <= 300` for `invoke`/`send`/`task_status`).

- [ ] **Step 1: Write the failing tests in `server/tests/test_mcp_server.py`**

```python
async def test_ui_delete_session_rejects_traversal_id(tmp_path: Path) -> None:
    server = create_server(session_store=SessionStore(tmp_path))
    payload = _extract_payload(await server.call_tool("magnitude_ui_delete_session", {"conversation_id": "../evil"}))
    assert payload["status"] == "error"
    assert payload["error"] == "invalid_conversation"


async def test_wait_seconds_bounds_enforced(tmp_path: Path) -> None:
    server = create_server(session_store=SessionStore(tmp_path))
    for tool_name, args in (
        ("magnitude_task_status", {"task_id": "abc", "wait_seconds": -1}),
        ("magnitude_task_status", {"task_id": "abc", "wait_seconds": 301}),
        ("magnitude_invoke_subagent", {"prompt": "hi", "mode": "chat", "wait_seconds": 301}),
        ("magnitude_send_message", {"conversation_id": "c1", "message": "hi", "wait_seconds": -1}),
    ):
        payload = _extract_payload(await server.call_tool(tool_name, args))
        assert payload["status"] == "error"
        assert payload["error"] == "invalid_request"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv --directory server run --no-sync pytest tests/test_mcp_server.py::test_ui_delete_session_rejects_traversal_id tests/test_mcp_server.py::test_wait_seconds_bounds_enforced -v`
Expected: FAIL.

- [ ] **Step 3: Implement the minimal guards in `server/src/magnitude_subagent/main.py`**

- Catch `ValueError` around `store.delete_session(conversation_id)` and return `_error_payload("invalid_conversation", str(exc))`.
- Add a helper `_validate_wait_seconds(value: int, *, maximum: int = 300) -> dict[str, Any] | None` inside `create_server` (or module scope) and call it at the start of `magnitude_invoke_subagent`, `magnitude_send_message`, and `magnitude_task_status` (and reuse it in the four `maximum=30` sidecar tools in Task 6).

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv --directory server run --no-sync pytest tests/test_mcp_server.py -v -W error`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add server/src/magnitude_subagent/main.py server/tests/test_mcp_server.py
git commit -m "fix(mcp): reject invalid delete IDs and bound wait_seconds"
```

---

### Task 6: Deduplicate the sidecar workflow tool wrapper in `main.py`

**Files:**
- Modify: `server/src/magnitude_subagent/main.py:867-958`
- Test: existing `server/tests/test_mcp_server.py`, `test_mcp_agent_workflows.py`, `test_deepagents_adapter.py`, `test_pal_adapter.py`

**Interfaces:**
- Consumes: `tm.try_reserve`, `client.resolve_model`, `tm.start_task`, `tm.release_reservation`.
- Produces: a single internal helper `_run_exclusive_workflow(...)` used by `magnitude_mcp_agent_review`, `magnitude_deepagents_plan`, and `magnitude_pal_chat`. External tool signatures and responses stay identical.

- [ ] **Step 1: Add `_run_exclusive_workflow` helper inside `create_server` in `server/src/magnitude_subagent/main.py`**

```python
async def _run_exclusive_workflow(
    label: str,
    prompt: str,
    model: str | None,
    wait_seconds: int,
    auto_load: bool,
    prepare: Callable[[], None],
    execute: Callable[[AgentRunRequest, Any], Awaitable[AgentRunResult]],
) -> dict[str, Any]:
```
The helper runs `prepare()`, checks `0 <= wait_seconds <= 30`, reserves exclusively under `label`, resolves `model` with `auto_load`, builds `AgentRunRequest(prompt=prompt, model=resolved, base_url=client.base_url, mode="chat")`, starts the task via `tm.start_task`, and releases the reservation in `finally`.

- [ ] **Step 2: Replace the bodies of `magnitude_mcp_agent_review`, `magnitude_deepagents_plan`, and `magnitude_pal_chat` with calls to `_run_exclusive_workflow`**

- [ ] **Step 3: Run full Python test suite and offline doctor**

Run:
```bash
uv --directory server run pytest -v -W error
uv --directory server run --no-sync magnitude-subagent doctor --offline --json
```
Expected: all tests pass with zero warnings; doctor reports `"status": "ok"`.

- [ ] **Step 4: Commit**

```bash
git add server/src/magnitude_subagent/main.py
git commit -m "refactor(mcp): deduplicate exclusive sidecar workflow handlers"
```

---

### Task 7: Resolve dead/unwired persona sampling hints (`temperature`, `top_p`)

**Decision needed before editing:** `personas.py` saves and validates `temperature` and `top_p`, `PersonaEditor.tsx` exposes inputs for them, and `test_mcp_server.py` tests persistence, **but neither `agent_runner.py` nor `main.py`'s `_summary_runner` passes them to inference**.

- [ ] **Step 1: Choose one direction**
  - **Option A (recommended, minimal):** Wire `temperature` and `top_p` into `_summary_runner` (`main.py:124-135`) when `persona_id` resolves to a custom persona, and note in `PersonaEditor.tsx` that sampling hints apply to text-only `json_summary` calls (since `LocalOpenAIAgentConfig` does not expose them).
  - **Option B (delete bloat):** If the Antigravity SDK does not support sampling hints and they are not needed for `json_summary`, remove the fields from `PersonaEditor.tsx` and deprecate them in `personas.py`.
- [ ] **Step 2: Write the regression test matching the chosen option, implement, run `pytest -v -W error` and `npm --prefix ui-src test`, and commit.**
