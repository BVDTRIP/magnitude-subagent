# Magnitude Subagent P0/P1 Hardening, Performance & UX Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix the verified P0 security/correctness defects in `magnitude-subagent`—including two critical runtime bugs discovered in live verification (`profile="lightweight"` silently hiding `skills_paths` under `AgentBehavior.MINIMAL`, and parallel child-subagent text interleaving + empty `invoke_subagent` args)—plus the 5 static-audit P0 fixes (`workspace_only` policy gap, `auto_load` VRAM race, orphan SDK `.db` files, inline UI metadata drift, `git push --force` denylist) and high-ROI P1 improvements.

**Architecture:** All changes preserve the existing single-package Python MCP server (`server/src/magnitude_subagent/`) and single-file React/Astryx UI (`ui-src/src/MagnitudeChatPage.tsx` -> `server/src/magnitude_subagent/ui/chat.html`). No new runtime dependencies, no SQLite session DB, and no custom WebSocket transport are added.

**Tech Stack:** Python 3.11–3.13 (`uv`, `mcp`, `google-antigravity`, `httpx`, `pytest`, `pytest-asyncio`, `respx`), React 19 + TypeScript + Vite (`@astryxdesign/core`, `@modelcontextprotocol/ext-apps`).

**Spec:** Derived from static audit and live baseline verification of `C:\Users\BVD\.gemini\config\plugins\magnitude-subagent` (commit `e863532`, 126 passing unit tests) and repo invariants in `AGENTS.md`.

## Global Constraints

- **Zero stdout in MCP server**: never print logs or banners to `stdout`; use `stderr` or structured tool responses (`AGENTS.md`).
- **Single UI entrypoint**: only `magnitude_open_chat` may declare `com.google.antigravity/ui.entrypoints` (`aux_pane`, `global`). Inline UI tools may set `ui.resourceUri` only (`AGENTS.md`).
- **Read-only child isolation**: `researcher` and `reviewer` must never gain write/shell tools or delegate to `coder`; `max_subagent_depth` remains clamped to `1..3` (`AGENTS.md`).
- **Loopback-only default**: `MAGNITUDE_BASE_URL` rejects non-loopback hosts unless `MAGNITUDE_ALLOW_REMOTE=1` (`AGENTS.md`).
- **Warnings as errors**: `uv --directory server run pytest -v -W error` and `uv --directory server run --no-sync magnitude-subagent doctor --offline --json` must pass before completion (`AGENTS.md`).
- **UI single-file bundle**: after any edit in `ui-src/`, run `npm --prefix ui-src run build` and verify `server/src/magnitude_subagent/ui/chat.html` is updated without committing `ui-src/node_modules/` or `ui-src/dist/`.

## Review Focus

1. `profile="lightweight"` (`AgentBehavior.MINIMAL`) with `skills=["magnitude-subagent-dev"]` or workspace auto-skills -> model MUST see the skill name and exact `SKILL.md` path in its instructions without needing `profile="full"` (Task 0).
2. `coding` mode with `allow_shell=False` attempting a file mutation outside `workspace` -> blocked by `policy.workspace_only(workspaces)` and `run_command` explicitly denied (Task 1).
3. `magnitude_invoke_subagent(..., auto_load=True)` or `magnitude_send_message(..., auto_load=True)` called while another task is running with `MAGNITUDE_MAX_CONCURRENT_TASKS > 1` -> returns `status: "busy"` instead of swapping VRAM mid-run (Task 3).
4. `SessionStore.delete_session(conv_id)` when `.db`, `.db-wal`, `.db-shm` exist alongside `.meta.json`/`.transcript.json` -> all 5 artifacts are removed and no orphan `.db` remains (Task 2).
5. Local model stalling mid-turn with no progress events -> `TaskManager` watchdog cancels the task after `max_idle_seconds`, transitions status to `failed` (`idle_timeout`), and frees the concurrency slot (Task 5).

---

## File Structure

- Modify: `server/src/magnitude_subagent/agent_runner.py` — `build_agent_config` policies, `_DESTRUCTIVE_PATTERNS`, `SessionStore.delete_session`, `SessionStore.list_sessions`/`append_turn`, `ToolResult` status tracking.
- Modify: `server/src/magnitude_subagent/main.py` — `INLINE_UI_META` on `magnitude_invoke_subagent` and `magnitude_send_message`; `exclusive=auto_load` reservation; pass `max_idle_seconds` env/default.
- Modify: `server/src/magnitude_subagent/magnitude_client.py` — short TTL cache on `_list_cli_models()` invalidated by `load_model()`.
- Modify: `server/src/magnitude_subagent/task_manager.py` — optional `max_idle_seconds` watchdog loop per running task.
- Modify: `ui-src/src/MagnitudeChatPage.tsx` — English-only copy, "New Chat" flow via `magnitude_invoke_subagent`, one-click "Load model & retry" on `model_mismatch`, error state badge on failed tool calls.
- Rebuild: `server/src/magnitude_subagent/ui/chat.html` — built output of `ui-src/`.
- Modify: `server/pyproject.toml` — align package version.
- Tests: `server/tests/test_agent_runner.py`, `server/tests/test_mcp_server.py`, `server/tests/test_magnitude_client.py`, `server/tests/test_task_manager.py`.

---

### Task 0: Fix Skill Visibility in `profile="lightweight"` (`AgentBehavior.MINIMAL`) & Multi-Subagent Stream Hygiene

**Files:**
- Modify: `server/src/magnitude_subagent/agent_runner.py:377-420,501-540`
- Test: `server/tests/test_agent_runner.py`

**Interfaces:**
- Consumes: `resolve_skills_paths` (returns resolved skill dirs or workspace skill roots)
- Produces: `_format_lightweight_skills_hint(skills_paths: list[str]) -> str` injected into `system_instructions` whenever `req.profile == "lightweight"` and skills exist (listing each discovered `SKILL.md` name + exact path in compact form so `AgentBehavior.MINIMAL` does not blind local models to skills); cleaner extraction of `invoke_subagent` args and final parent text in `run_agent_turn`.

- [ ] **Step 1: Write failing tests in `server/tests/test_agent_runner.py`**

```python
def test_lightweight_profile_injects_compact_skill_pointers_into_system_instructions(tmp_path):
    skill_dir = tmp_path / ".agents" / "skills" / "my-skill"
    skill_dir.mkdir(parents=True)
    skill_file = skill_dir / "SKILL.md"
    skill_file.write_text("---\nname: my-skill\ndescription: Test skill\n---\n# Body\n", encoding="utf-8")

    req = AgentRunRequest(
        prompt="use my-skill",
        model="m1",
        base_url="http://127.0.0.1:10100/inference/v1",
        workspace=str(tmp_path),
        mode="readonly",
        profile="lightweight",
        skills=["my-skill"],
    )
    cfg, _ = build_agent_config(req, tmp_path / "sessions")
    assert cfg.system_instructions is not None
    assert "my-skill" in cfg.system_instructions
    assert str(skill_file) in cfg.system_instructions
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv --directory server run pytest tests/test_agent_runner.py -k "lightweight_profile_injects" -v -W error`
Expected: FAIL (`cfg.system_instructions` is `None`).

- [ ] **Step 3: Implement compact skill pointer injection in `agent_runner.py`**

Add `_format_lightweight_skills_hint(skills_paths: list[str]) -> str` that scans each path in `skills_paths` (checking both `<path>/SKILL.md` and `<path>/*/SKILL.md`), extracts `name` from YAML frontmatter (or folder name), and formats a compact `<available_skills>` block instructing the model to `view_file` the exact `SKILL.md` path when relevant. Append it to `system_instructions` when `req.profile == "lightweight"` and at least one `SKILL.md` is found.
Also inspect `types.ToolCall` fields on `invoke_subagent` chunks (e.g. `arguments` / `raw_args` / `args`) so child role/prompt args are captured instead of `{}` when available, and check whether `response.text()` vs last assistant turn chunk avoids interleaving parallel child streams.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv --directory server run pytest tests/test_agent_runner.py -v -W error`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add server/src/magnitude_subagent/agent_runner.py server/tests/test_agent_runner.py
git commit -m "fix(skills): expose resolved SKILL.md paths under lightweight AgentBehavior.MINIMAL"
```

---

### Task 1: Enforce `workspace_only` Policy & `git push --force` Denylist

**Files:**
- Modify: `server/src/magnitude_subagent/agent_runner.py:28-64,454-467`
- Test: `server/tests/test_agent_runner.py`

**Interfaces:**
- Consumes: `google.antigravity.hooks.policy.workspace_only`, `policy.deny`, `policy.allow_all`
- Produces: `build_agent_config(req: AgentRunRequest, save_dir: Path) -> tuple[LocalOpenAIAgentConfig, bool]` with workspace confinement active whenever `workspaces` is non-empty, and `is_destructive_command(args: dict[str, Any]) -> bool` blocking `git push --force` / `-f`.

- [ ] **Step 1: Write failing tests in `server/tests/test_agent_runner.py`**

```python
@pytest.mark.parametrize(
    "cmd",
    [
        "git push --force origin main",
        "git push -f origin main",
        "git push origin main --force-with-lease",
    ],
)
def test_destructive_command_blocks_force_push(cmd):
    assert is_destructive_command({"CommandLine": cmd}) is True


def test_coding_without_shell_still_enforces_workspace_only_and_denies_shell(tmp_path):
    req = AgentRunRequest(
        prompt="edit file",
        model="m1",
        base_url="http://127.0.0.1:10100/inference/v1",
        workspace=str(tmp_path),
        mode="coding",
        allow_shell=False,
    )
    cfg, sandbox_requested = build_agent_config(req, tmp_path / "sessions")
    assert sandbox_requested is False
    names = [getattr(p, "name", "") for p in (cfg.policies or [])]
    assert any("workspace" in n.lower() for n in names)
    assert "deny_shell_disabled" in names
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv --directory server run pytest tests/test_agent_runner.py -k "force_push or coding_without_shell" -v -W error`
Expected: FAIL (force push returns False; `cfg.policies` only has `confirm_run_command`).

- [ ] **Step 3: Update `_DESTRUCTIVE_PATTERNS` and `build_agent_config` in `server/src/magnitude_subagent/agent_runner.py`**

Add `re.compile(r"\bgit\s+push\b.*\s(?:--force(?:-with-lease)?|-f)\b")` to `_DESTRUCTIVE_PATTERNS`.
In `build_agent_config`, replace the `if sandbox_requested: ... else: ...` policy block:
- Always prepend `policy.deny("run_command", when=is_destructive_command, name="deny_destructive_shell")` when `sandbox_requested` is True, or `policy.deny("run_command", name="deny_shell_disabled")` when `sandbox_requested` is False.
- Whenever `workspaces` is non-empty, include `policy.workspace_only(workspaces)` (note `policy.workspace_only` returns `list[Policy]`, so extend/flatten via `policy.flatten_policies` or `*policy.workspace_only(workspaces)` — verify SDK `config.policies` accepts nested or flattened list identically to existing line 461).
- Append `policy.allow_all()` so headless subagents never hang on interactive prompts.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv --directory server run pytest tests/test_agent_runner.py -v -W error`
Expected: PASS (all existing + new tests green).

- [ ] **Step 5: Commit**

```bash
git add server/src/magnitude_subagent/agent_runner.py server/tests/test_agent_runner.py
git commit -m "fix(security): enforce workspace_only without shell and block git force push"
```

---

### Task 2: Clean SDK `.db` Artifacts on Delete & Avoid Reading Transcripts in `list_sessions()`

**Files:**
- Modify: `server/src/magnitude_subagent/agent_runner.py:114-197,546-578`
- Test: `server/tests/test_agent_runner.py`

**Interfaces:**
- Produces: `SessionStore.delete_session(conversation_id: str) -> bool` removing `.meta.json`, `.transcript.json`, `.db`, `.db-wal`, `.db-shm`; `SessionStore.append_turn` updating `turn_count`, `last_prompt`, `last_reply` in `.meta.json`; `SessionStore.list_sessions` reading `.meta.json` only (falling back to `.transcript.json` only if `turn_count` is absent).

- [ ] **Step 1: Write failing tests in `server/tests/test_agent_runner.py`**

```python
def test_delete_session_removes_sdk_db_and_wal_files(tmp_path):
    store = SessionStore(save_dir=tmp_path)
    store.save_metadata("conv-1", {"model": "m1"})
    store.append_turn("conv-1", {"prompt": "hi", "text": "hello"})
    for suffix in (".db", ".db-wal", ".db-shm"):
        (tmp_path / f"conv-1{suffix}").write_bytes(b"sqlite")

    assert store.delete_session("conv-1") is True
    for suffix in (".meta.json", ".transcript.json", ".db", ".db-wal", ".db-shm"):
        assert not (tmp_path / f"conv-1{suffix}").exists()


def test_list_sessions_uses_meta_summary_without_reading_transcript(tmp_path, monkeypatch):
    store = SessionStore(save_dir=tmp_path)
    store.save_metadata("conv-fast", {"model": "m1", "mode": "chat"})
    store.append_turn("conv-fast", {"prompt": "ping", "text": "pong"})

    def _boom(_conv_id):
        raise AssertionError("list_sessions should not read transcript when meta summary exists")

    monkeypatch.setattr(store, "load_transcript", _boom)
    sessions = store.list_sessions()
    assert len(sessions) == 1
    assert sessions[0]["turn_count"] == 1
    assert sessions[0]["last_prompt"] == "ping"
    assert sessions[0]["last_reply"] == "pong"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv --directory server run pytest tests/test_agent_runner.py -k "removes_sdk_db or uses_meta_summary" -v -W error`
Expected: FAIL (`.db` files remain; `load_transcript` called by `list_sessions`).

- [ ] **Step 3: Update `SessionStore` in `server/src/magnitude_subagent/agent_runner.py`**

- In `delete_session`, iterate over `.meta.json`, `.transcript.json`, `.db`, `.db-wal`, `.db-shm` for `safe_id` (using `_validate_conversation_id`).
- In `append_turn`, after writing `.transcript.json`, if `.meta.json` exists, update its `turn_count`, `last_prompt` (`[:140]`), `last_reply` (`[:140]`), and `updated_at`.
- In `list_sessions`, read `turn_count`/`last_prompt`/`last_reply` directly from `meta` when `"turn_count" in meta`; fall back to `self.load_transcript(conv_id)` only for legacy metadata files.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv --directory server run pytest tests/test_agent_runner.py -v -W error`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add server/src/magnitude_subagent/agent_runner.py server/tests/test_agent_runner.py
git commit -m "fix(sessions): clean SDK sqlite artifacts on delete and cache turn summary in meta"
```

---

### Task 3: Fix `auto_load` Exclusive Reservation & Add Inline UI Metadata

**Files:**
- Modify: `server/src/magnitude_subagent/main.py:29-40,187-260`
- Test: `server/tests/test_mcp_server.py`

**Interfaces:**
- Produces: `INLINE_UI_META = {"ui": {"resourceUri": APP_URI}}` (no `com.google.antigravity/ui` entrypoints) attached to `magnitude_invoke_subagent` and `magnitude_send_message`; `try_reserve(..., exclusive=auto_load)` on both tools.

- [ ] **Step 1: Write failing tests in `server/tests/test_mcp_server.py`**

```python
@pytest.mark.asyncio
async def test_auto_load_requires_exclusive_reservation_when_multi_concurrent(tmp_path):
    # With max_concurrent=2 and 1 active task, auto_load=True must return status="busy"
    ...

def test_inline_ui_meta_present_without_duplicate_entrypoints():
    server = create_server()
    tools = {t.name: t for t in server._tool_manager.list_tools()}
    assert tools["magnitude_invoke_subagent"].meta == {"ui": {"resourceUri": APP_URI}}
    assert tools["magnitude_send_message"].meta == {"ui": {"resourceUri": APP_URI}}
    entrypoint_tools = [
        name for name, t in tools.items()
        if isinstance(t.meta, dict) and "com.google.antigravity/ui" in t.meta
    ]
    assert entrypoint_tools == ["magnitude_open_chat"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv --directory server run pytest tests/test_mcp_server.py -k "auto_load_requires_exclusive or inline_ui_meta" -v -W error`
Expected: FAIL.

- [ ] **Step 3: Update `server/src/magnitude_subagent/main.py`**

- Define `INLINE_UI_META: dict[str, Any] = {"ui": {"resourceUri": APP_URI}}`.
- Pass `meta=INLINE_UI_META` to `@server.tool(...)` on `magnitude_invoke_subagent` and `magnitude_send_message`.
- Change `exclusive=False` to `exclusive=auto_load` in `tm.try_reserve(...)` inside both `magnitude_invoke_subagent` and `magnitude_send_message`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv --directory server run pytest tests/test_mcp_server.py -v -W error`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add server/src/magnitude_subagent/main.py server/tests/test_mcp_server.py
git commit -m "fix(mcp): use exclusive reservation for auto_load and wire inline UI meta"
```

---

### Task 4: Short TTL Cache on `MagnitudeClient._list_cli_models()`

**Files:**
- Modify: `server/src/magnitude_subagent/magnitude_client.py:76-231`
- Test: `server/tests/test_magnitude_client.py`

**Interfaces:**
- Produces: `MagnitudeClient(..., cli_cache_ttl: float = 10.0)` caching `_list_cli_models()` results for `cli_cache_ttl` seconds and invalidating cache in `load_model()` (before calling `get_active_models()`).

- [ ] **Step 1: Write failing tests in `server/tests/test_magnitude_client.py`**

```python
@pytest.mark.asyncio
async def test_cli_models_cache_reuses_result_within_ttl_and_invalidates_on_load(monkeypatch):
    # Verify create_subprocess_exec is called once across two get_status() calls within TTL,
    # and called again after load_model() invalidates the cache.
    ...
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv --directory server run pytest tests/test_magnitude_client.py -k "cli_models_cache" -v -W error`
Expected: FAIL (subprocess spawned twice).

- [ ] **Step 3: Implement TTL cache in `server/src/magnitude_subagent/magnitude_client.py`**

Store `self._cli_cache: tuple[float, list[MagnitudeModelInfo]] | None = None` and `self.cli_cache_ttl = cli_cache_ttl`. In `_list_cli_models()`, return cached list if `time.monotonic() - ts < self.cli_cache_ttl`; do not cache `None` failures. Add `self._invalidate_cli_cache()` and call it before `get_active_models()` inside `load_model()`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv --directory server run pytest tests/test_magnitude_client.py -v -W error`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add server/src/magnitude_subagent/magnitude_client.py server/tests/test_magnitude_client.py
git commit -m "perf(client): add 10s TTL cache for magnitude CLI model list"
```

---

### Task 5: Idle Watchdog in `TaskManager` & Tool Result Status Tracking

**Files:**
- Modify: `server/src/magnitude_subagent/task_manager.py:39-225`
- Modify: `server/src/magnitude_subagent/agent_runner.py:510-526`
- Test: `server/tests/test_task_manager.py`

**Interfaces:**
- Produces: `TaskManager(max_concurrent=None, max_history=100, max_idle_seconds: float | None = None)` (reads `MAGNITUDE_MAX_IDLE_SECONDS`, default `300.0`, `0` disables). When a running task produces no progress update for `max_idle_seconds`, cancels it and sets `entry.status = "failed"`, `entry.error = "idle_timeout: ..."` while freeing the concurrency slot.
- Produces: `tool_calls` entries in `agent_runner.py` optionally recording `"status": "error"` when a `types.ToolResult` carries an error indicator.

- [ ] **Step 1: Write failing test in `server/tests/test_task_manager.py`**

```python
@pytest.mark.asyncio
async def test_idle_watchdog_cancels_stalled_task():
    tm = TaskManager(max_concurrent=1, max_idle_seconds=0.08)
    async def stalled_runner(_req):
        await asyncio.sleep(5)
        return AgentRunResult(conversation_id="c", model="m", text="never")
    res = await tm.start_task(req, stalled_runner, wait_seconds=0)
    await asyncio.sleep(0.2)
    status = await tm.get_status(res["task_id"])
    assert status["status"] == "failed"
    assert "idle_timeout" in status["error"]
    assert tm.is_busy() is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv --directory server run pytest tests/test_task_manager.py -k "idle_watchdog" -v -W error`
Expected: FAIL (`TypeError` on `max_idle_seconds` / task stays `running`).

- [ ] **Step 3: Implement watchdog in `task_manager.py` and `ToolResult` tracking in `agent_runner.py`**

In `TaskManager.start_task`, if `self.max_idle_seconds > 0`, spawn a lightweight watchdog coroutine that sleeps `min(1.0, self.max_idle_seconds / 2)` while `not async_task.done()`, checks `time.monotonic() - entry.last_activity_at >= self.max_idle_seconds`, sets `entry.timed_out = True`, and cancels `async_task`; cancel the watchdog in `_on_done`. In `_sync_done_state`, if `entry.timed_out` and `t.cancelled()`, set `status = "failed"` and `error = f"idle_timeout: no activity for {self.max_idle_seconds}s"`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv --directory server run pytest tests/test_task_manager.py tests/test_agent_runner.py -v -W error`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add server/src/magnitude_subagent/task_manager.py server/src/magnitude_subagent/agent_runner.py server/tests/test_task_manager.py
git commit -m "feat(tasks): add idle timeout watchdog and tool result error tracking"
```

---

### Task 6: Polish `MagnitudeChatPage.tsx`, Rebuild UI Bundle & Align Version

**Files:**
- Modify: `ui-src/src/MagnitudeChatPage.tsx`
- Rebuild: `server/src/magnitude_subagent/ui/chat.html`
- Modify: `server/pyproject.toml`

**Interfaces:**
- Consumes: `magnitude_invoke_subagent`, `magnitude_send_message(auto_load=True)`
- Produces: English-only UI copy, "New Chat" button (resets selection so composer calls `magnitude_invoke_subagent(prompt, mode="chat")` when `selectedConversationId` is null), one-click "Load & Retry" action when `error === "model_mismatch"`, and version `0.4.1` aligned between `pyproject.toml` and `MagnitudeChatPage.tsx`.

- [ ] **Step 1: Update `ui-src/src/MagnitudeChatPage.tsx` and `server/pyproject.toml`**

1. Replace Italian strings (`Fase:`, `ultimo evento ... fa`, `Magnitude sta elaborando...`, `Nessuna sessione Magnitude selezionata`, placeholders) with concise English equivalents.
2. Add a **"New Chat"** ghost button in the header (`setSelectedConversationId(null); setSelectedMeta(null); setTranscript([]);`).
3. When `selectedConversationId` is null and the user submits in `ChatComposer`, call `magnitude_invoke_subagent({ prompt, mode: 'chat', wait_seconds: 30 })` instead of disabling the composer.
4. Track `mismatchRetry: { conversationId: string; message: string; expectedModel: string } | null` when `applyPayload` receives `data.error === 'model_mismatch'`, and render a "Load & Retry" button inside the error `Banner` that retries `magnitude_send_message` with `auto_load: true`.
5. Update version to `0.4.1` in `server/pyproject.toml` and `new App({ name: 'Magnitude Chat', version: '0.4.1' }, {})`.

- [ ] **Step 2: Rebuild single-file UI bundle & run full verification suite**

```bash
npm --prefix ui-src run build
uv --directory server run pytest -v -W error
uv --directory server run --no-sync magnitude-subagent doctor --offline --json
```
Expected: Vite build updates `server/src/magnitude_subagent/ui/chat.html`, all pytest tests pass with `-W error`, and `doctor --offline --json` exits `0`.

- [ ] **Step 3: Commit**

```bash
git add ui-src/src/MagnitudeChatPage.tsx server/src/magnitude_subagent/ui/chat.html server/pyproject.toml
git commit -m "feat(ui): add New Chat, model_mismatch retry, English copy, and align v0.4.1"
```

---

## Subagent Call Structures & Skill Calling Verification Matrix

Use these exact MCP call patterns to verify single-subagent, multi-subagent (nested), and skill-calling execution end-to-end against live Magnitude.

### 1. Single Subagent + Skill Calling Verification
```json
{
  "tool": "magnitude_invoke_subagent",
  "arguments": {
    "prompt": "Apply the `magnitude-subagent-dev` skill. Quote verbatim: (1) the two Astryx UI rebuild commands, (2) the exact 4 CI check names in the Pre-PR checklist, and (3) the exact path of the SKILL.md you read.",
    "workspace": "C:\\Users\\BVD\\.gemini\\config\\plugins\\magnitude-subagent",
    "mode": "readonly",
    "profile": "lightweight",
    "skills": ["magnitude-subagent-dev"],
    "enable_subagents": false,
    "wait_seconds": 60
  }
}
```
**Proof criteria (did it ACTUALLY use the skill?):**
- `tool_calls` contains a `view_file` (or equivalent read) targeting `.agents/skills/magnitude-subagent-dev/SKILL.md` (or SDK injected the skill content).
- Output contains exact canary strings from `SKILL.md`: `npm --prefix ui-src ci --no-audit --no-fund`, `npm --prefix ui-src run build`, and `Privacy & Portability Audit`.

### 2. Multi-Subagent (Nested Delegation) + Skill Calling Verification
```json
{
  "tool": "magnitude_invoke_subagent",
  "arguments": {
    "prompt": "Follow `magnitude-subagent-dev`. Delegate TWO separate child subagents using invoke_subagent: (1) invoke `researcher` to inspect `server/src/magnitude_subagent/agent_runner.py` policies around line 454-466, and (2) invoke `reviewer` to check `server/src/magnitude_subagent/main.py` around lines 187-260 for `auto_load` reservation and `INLINE_UI_META`. Synthesize both findings.",
    "workspace": "C:\\Users\\BVD\\.gemini\\config\\plugins\\magnitude-subagent",
    "mode": "readonly",
    "profile": "lightweight",
    "skills": ["magnitude-subagent-dev"],
    "enable_subagents": true,
    "max_subagent_depth": 2,
    "max_tool_calls": 25,
    "max_model_calls": 15,
    "wait_seconds": 60
  }
}
```
**Proof criteria:**
- `tool_calls` includes `invoke_subagent` calls targeting both `researcher` and `reviewer` (multi-subagent delegation verified).
- Neither child subagent escalates to `edit_file`, `create_file`, or `run_command`.
- Final answer accurately cites both files and adheres to `magnitude-subagent-dev` invariants.

### 3. Multi-Turn Continuation Verification
```json
{
  "tool": "magnitude_send_message",
  "arguments": {
    "conversation_id": "<conversation_id from Call 1 or 2>",
    "message": "Now list the exact pytest command from `magnitude-subagent-dev` that treats warnings as errors.",
    "wait_seconds": 45
  }
}
```
