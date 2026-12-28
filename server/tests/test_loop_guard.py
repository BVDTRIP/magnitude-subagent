"""Tests for magnitude_subagent.loop_guard and its AgentRunner integration."""

from __future__ import annotations

import pytest
from google.antigravity.types import ToolCall, ToolResult

from magnitude_subagent.agent_runner import AgentRunRequest, SessionStore, run_agent_turn
from magnitude_subagent.loop_guard import LoopGuard


def test_consecutive_identical_batch_steers_at_3_halts_at_4_and_survives_mutations() -> None:
    guard = LoopGuard()
    batch = [{"name": "edit_file", "args": {"path": "a.py", "line": 1}}]

    assert guard.observe_batch(batch, mutating=True)["action"] == "ok"
    assert guard.observe_batch(batch, mutating=True)["action"] == "ok"
    v3 = guard.observe_batch(batch, mutating=True)
    assert v3["action"] == "steer"
    assert v3.get("message")
    v4 = guard.observe_batch(batch, mutating=True)
    assert v4["action"] == "halt"
    assert v4.get("reason")


def test_alternating_pure_read_cycle_steers_then_halts() -> None:
    guard = LoopGuard()
    call_a = [{"name": "view_file", "args": {"path": "a.py"}}]
    call_b = [{"name": "view_file", "args": {"path": "b.py"}}]

    assert guard.observe_batch(call_a)["action"] == "ok"
    assert guard.observe_batch(call_b)["action"] == "ok"
    assert guard.observe_batch(call_a)["action"] == "ok"
    assert guard.observe_batch(call_b)["action"] == "ok"

    # 5th step: 3rd occurrence of A -> steer
    v5 = guard.observe_batch(call_a)
    assert v5["action"] == "steer"
    assert v5.get("message")

    # Continuing alternating cycle -> 6th step steers (3rd B), 7th step halts (4th A)
    v6 = guard.observe_batch(call_b)
    assert v6["action"] in {"steer", "halt"}
    v7 = guard.observe_batch(call_a)
    assert v7["action"] == "halt"
    assert v7.get("reason")


def test_mutation_epoch_resets_read_window_for_edit_read_cycles() -> None:
    guard = LoopGuard()
    read_call = [{"name": "view_file", "args": {"path": "app.py"}}]
    edit_call = [{"name": "edit_file", "args": {"path": "app.py"}}]

    for _ in range(8):
        assert guard.observe_batch(edit_call, mutating=True, had_error=False)["action"] == "ok"
        assert guard.observe_batch(read_call, mutating=False, had_error=False)["action"] == "ok"


def test_repeated_nontrivial_narration_steers_at_3_halts_at_4() -> None:
    guard = LoopGuard()
    narration = "Let me check the configuration file once more."

    assert guard.observe_batch([{"name": "list_dir", "args": {"i": 1}}], narration=narration)["action"] == "ok"
    assert guard.observe_batch([{"name": "list_dir", "args": {"i": 2}}], narration=narration)["action"] == "ok"
    assert guard.observe_batch([{"name": "list_dir", "args": {"i": 3}}], narration=narration)["action"] == "steer"
    assert guard.observe_batch([{"name": "list_dir", "args": {"i": 4}}], narration=narration)["action"] == "halt"


def test_short_narration_does_not_trip_narration_detector() -> None:
    guard = LoopGuard()
    for i in range(6):
        res = guard.observe_batch([{"name": "list_dir", "args": {"i": i}}], narration="short")
        assert res["action"] == "ok"


def test_failing_rounds_steer_at_3_halt_at_6_and_reset_on_non_error() -> None:
    guard = LoopGuard()

    for i in range(2):
        assert guard.observe_batch([{"name": "view_file", "args": {"i": i}}], had_error=True)["action"] == "ok"
    assert guard.observe_batch([{"name": "view_file", "args": {"i": 2}}], had_error=True)["action"] == "steer"

    # Non-error batch resets failing rounds streak
    assert guard.observe_batch([{"name": "view_file", "args": {"i": 3}}], had_error=False)["action"] == "ok"
    assert guard.observe_batch([{"name": "view_file", "args": {"i": 4}}], had_error=True)["action"] == "ok"
    assert guard.observe_batch([{"name": "view_file", "args": {"i": 5}}], had_error=True)["action"] == "ok"
    assert guard.observe_batch([{"name": "view_file", "args": {"i": 6}}], had_error=True)["action"] == "steer"
    assert guard.observe_batch([{"name": "view_file", "args": {"i": 7}}], had_error=True)["action"] == "steer"
    assert guard.observe_batch([{"name": "view_file", "args": {"i": 8}}], had_error=True)["action"] == "steer"
    assert guard.observe_batch([{"name": "view_file", "args": {"i": 9}}], had_error=True)["action"] == "halt"


def test_per_executable_streak_pools_variants_and_resets_only_on_mutating_success() -> None:
    guard = LoopGuard()

    def fail_npm(idx: int, exe: str) -> dict[str, str]:
        return guard.observe_batch(
            [{"name": "run_command", "args": {"cmd": f"{exe} test {idx}"}}],
            had_error=True,
            mutating=False,
            failed_executables=[exe],
        )

    assert fail_npm(1, "npm")["action"] == "ok"
    assert fail_npm(2, r"C:\nodejs\npm.cmd")["action"] == "ok"
    assert fail_npm(3, "/usr/local/bin/NPM.EXE")["action"] == "steer"

    # Read-only success resets failing-rounds streak, NOT per-executable streak!
    assert guard.observe_batch(
        [{"name": "view_file", "args": {"path": "package.json"}}],
        had_error=False,
        mutating=False,
    )["action"] == "ok"

    # Next two npm failures hit 4 and 5 -> still steer, 6 -> halt!
    assert fail_npm(4, "npm.bat")["action"] == "steer"
    assert fail_npm(5, "npm.ps1")["action"] == "steer"
    assert fail_npm(6, r"C:\nodejs\npm.cmd")["action"] == "halt"

    # Successful mutating call resets per-executable streak
    assert guard.observe_batch(
        [{"name": "edit_file", "args": {"path": "package.json"}}],
        had_error=False,
        mutating=True,
    )["action"] == "ok"
    assert fail_npm(7, "npm")["action"] == "ok"


@pytest.mark.asyncio
async def test_run_agent_turn_attaches_hint_and_loop_guard_alerts(tmp_path) -> None:
    class FakeTextChunk:
        def __init__(self, text: str):
            self.text = text

    class FakeChunkResponse:
        @property
        async def chunks(self):
            for idx in range(1, 4):
                call_id = f"tc{idx}"
                yield ToolCall(id=call_id, name="view_file", args={"path": "missing.py"}, step_index=idx)
                await self.hook.run(
                    None,
                    ToolResult(
                        id=call_id,
                        name="view_file",
                        error="ENOENT: no such file or directory",
                    ),
                )
            yield FakeTextChunk("Stopped after checking.")

        async def text(self) -> str:
            return "Stopped after checking."

    class FakeAgent:
        def __init__(self, config):
            self.conversation_id = "conv-hints-guard"
            self.hooks = config.hooks or []

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def chat(self, prompt: str):
            response = FakeChunkResponse()
            response.hook = self.hooks[0]
            return response

    events: list[dict] = []
    store = SessionStore(tmp_path / "sessions")
    req = AgentRunRequest(
        prompt="check missing file",
        model="m1",
        base_url="http://127.0.0.1:10100/inference/v1",
        workspace=str(tmp_path),
        mode="readonly",
    )

    result = await run_agent_turn(req, store, agent_factory=FakeAgent, on_progress=events.append)

    assert len(result.tool_calls) == 3
    for entry in result.tool_calls:
        assert entry["status"] == "error"
        assert "hint" in entry and entry["hint"]

    assert result.loop_guard_alerts
    assert result.loop_guard_alerts[0]["action"] == "steer"

    tool_result_events = [e for e in events if e["phase"] == "tool_result"]
    assert any("loop_guard_alerts" in e and e["loop_guard_alerts"] for e in tool_result_events)
