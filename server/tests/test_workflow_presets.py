"""Unit and MCP integration tests for declarative workflow presets."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from magnitude_subagent.agent_runner import AgentRunRequest, AgentRunResult, SessionStore
from magnitude_subagent.main import create_server
from magnitude_subagent.magnitude_client import MagnitudeClient
from magnitude_subagent.workflow_presets import WorkflowPresetStore


def _extract_payload(call_result) -> dict:
    if isinstance(call_result, dict):
        return call_result
    if isinstance(call_result, tuple) and len(call_result) == 2 and isinstance(call_result[1], dict):
        return call_result[1]
    if isinstance(call_result, list) and call_result:
        text = getattr(call_result[0], "text", None)
        if isinstance(text, str):
            return json.loads(text)
    if hasattr(call_result, "structuredContent") and isinstance(call_result.structuredContent, dict):
        return call_result.structuredContent
    if hasattr(call_result, "content") and call_result.content:
        return json.loads(call_result.content[0].text)
    raise AssertionError(f"Unexpected call_tool return format: {call_result!r}")


def test_workflow_preset_store_crud_and_persistence(tmp_path: Path) -> None:
    db_path = tmp_path / "state" / "workflow-presets.sqlite3"
    store = WorkflowPresetStore(db_path)

    saved = store.save(
        name="Security Audit",
        engine="agent",
        mode="readonly",
        prompt_template="Audit {target} for security issues.",
        persona_id="reviewer",
        max_model_calls=15,
    )
    assert saved["id"]
    assert saved["name"] == "Security Audit"
    assert saved["engine"] == "agent"
    assert saved["mode"] == "readonly"
    assert saved["persona_id"] == "reviewer"
    assert saved["prompt_template"] == "Audit {target} for security issues."
    assert saved["max_model_calls"] == 15

    # Reload from a fresh instance to verify SQLite persistence.
    reloaded = WorkflowPresetStore(db_path)
    assert reloaded.get(saved["id"]) == saved
    assert reloaded.list() == [saved]

    updated = reloaded.save(
        name="Deep Audit",
        engine="deepagents",
        mode="coding",
        prompt_template="Run deep audit on {target}.",
        persona_id=None,
        max_model_calls=30,
        preset_id=saved["id"],
    )
    assert updated["id"] == saved["id"]
    assert updated["engine"] == "deepagents"
    assert updated["mode"] == "coding"
    assert updated["persona_id"] is None
    assert updated["max_model_calls"] == 30
    assert WorkflowPresetStore(db_path).list() == [updated]

    with pytest.raises(KeyError):
        reloaded.save(
            name="Missing",
            engine="agent",
            mode="chat",
            prompt_template="Hello",
            preset_id="preset-missing",
        )

    assert reloaded.delete(saved["id"]) is True
    assert reloaded.delete(saved["id"]) is False
    assert WorkflowPresetStore(db_path).get(saved["id"]) is None
    assert WorkflowPresetStore(db_path).list() == []


def test_workflow_preset_validation_rejects_invalid_fields(tmp_path: Path) -> None:
    store = WorkflowPresetStore(tmp_path / "workflow-presets.sqlite3")

    for engine in ("agent", "deepagents", "mcp_agent"):
        preset = store.save(f"Preset {engine}", engine, "coding", "Run task")
        assert preset["engine"] == engine

    for mode in ("coding", "readonly", "chat"):
        preset = store.save(f"Preset {mode}", "agent", mode, "Run task")
        assert preset["mode"] == mode

    assert store.save("Min calls", "agent", "chat", "Run", max_model_calls=1)["max_model_calls"] == 1
    assert store.save("Max calls", "agent", "chat", "Run", max_model_calls=100)["max_model_calls"] == 100

    with pytest.raises(ValueError, match="engine"):
        store.save("Bad engine", "unknown_engine", "coding", "Run")

    with pytest.raises(ValueError, match="mode"):
        store.save("Bad mode", "agent", "admin", "Run")

    for bad_name in ("", "   ", "n" * 101):
        with pytest.raises(ValueError):
            store.save(bad_name, "agent", "coding", "Run")

    for bad_template in ("", "   ", "t" * 16001):
        with pytest.raises(ValueError):
            store.save("Valid name", "agent", "coding", bad_template)

    for bad_calls in (0, -5, 101, True, False):
        with pytest.raises(ValueError, match="max_model_calls"):
            store.save("Valid name", "agent", "coding", "Run", max_model_calls=bad_calls)


@pytest.mark.asyncio
async def test_mcp_workflow_preset_tools(tmp_path: Path) -> None:
    server = create_server(session_store=SessionStore(tmp_path / "state"))

    initial = _extract_payload(await server.call_tool("magnitude_list_workflow_presets", {}))
    assert initial["status"] == "ok"
    builtin_presets = initial["presets"]
    assert [p["id"] for p in builtin_presets] == ["preset-builtin-agentic-pev"]

    invalid = _extract_payload(
        await server.call_tool(
            "magnitude_save_workflow_preset",
            {
                "name": "Invalid",
                "engine": "bad_engine",
                "mode": "coding",
                "prompt_template": "Do work",
            },
        )
    )
    assert invalid["status"] == "error"
    assert invalid["error"] == "invalid_workflow_preset"

    saved = _extract_payload(
        await server.call_tool(
            "magnitude_save_workflow_preset",
            {
                "name": "MCP Review",
                "engine": "mcp_agent",
                "mode": "readonly",
                "prompt_template": "Review PR changes",
                "persona_id": "reviewer",
                "max_model_calls": 25,
            },
        )
    )
    assert saved["status"] == "ok"
    preset = saved["preset"]
    assert preset["name"] == "MCP Review"
    assert preset["engine"] == "mcp_agent"

    listed = _extract_payload(await server.call_tool("magnitude_list_workflow_presets", {}))
    assert listed["status"] == "ok"
    assert preset in listed["presets"]
    assert len(listed["presets"]) == len(builtin_presets) + 1

    missing_update = _extract_payload(
        await server.call_tool(
            "magnitude_save_workflow_preset",
            {
                "name": "Missing",
                "engine": "agent",
                "mode": "chat",
                "prompt_template": "Hi",
                "preset_id": "preset-does-not-exist",
            },
        )
    )
    assert missing_update["status"] == "error"
    assert missing_update["error"] == "unknown_workflow_preset"

    deleted = _extract_payload(
        await server.call_tool("magnitude_delete_workflow_preset", {"preset_id": preset["id"]})
    )
    assert deleted == {"status": "ok", "preset_id": preset["id"]}

    deleted_again = _extract_payload(
        await server.call_tool("magnitude_delete_workflow_preset", {"preset_id": preset["id"]})
    )
    assert deleted_again["status"] == "error"
    assert deleted_again["error"] == "unknown_workflow_preset"

    after = _extract_payload(await server.call_tool("magnitude_list_workflow_presets", {}))
    assert after == {"status": "ok", "presets": builtin_presets}


@pytest.mark.asyncio
async def test_mcp_run_workflow_preset_executes_agent_and_rejects_unknown(tmp_path: Path, monkeypatch) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    client.resolve_model = AsyncMock(return_value="m1")
    runner = AsyncMock(return_value=AgentRunResult(conversation_id="c-wp", model="m1", text="done"))
    server = create_server(
        magnitude_client=client,
        session_store=SessionStore(tmp_path / "state"),
        runner=runner,
    )

    missing = _extract_payload(
        await server.call_tool(
            "magnitude_run_workflow_preset",
            {"preset_id": "preset-does-not-exist", "prompt": "Check auth"},
        )
    )
    assert missing["status"] == "error"
    assert missing["error"] == "unknown_workflow_preset"

    # 1. Placeholder replacement ("{prompt}") with agent engine, persona_id, mode, max_model_calls.
    saved_placeholder = _extract_payload(
        await server.call_tool(
            "magnitude_save_workflow_preset",
            {
                "name": "Placeholder Review",
                "engine": "agent",
                "mode": "readonly",
                "prompt_template": "Focus on security.\nTask: {prompt}\nReturn findings.",
                "persona_id": "reviewer",
                "max_model_calls": 12,
            },
        )
    )["preset"]

    res1 = _extract_payload(
        await server.call_tool(
            "magnitude_run_workflow_preset",
            {
                "preset_id": saved_placeholder["id"],
                "prompt": "Audit token parser",
                "workspace": str(workspace),
                "model": "m1",
                "auto_load": True,
            },
        )
    )
    assert res1["status"] == "completed"
    assert res1["text"] == "done"
    client.resolve_model.assert_awaited_with("m1", auto_load=True)
    req1: AgentRunRequest = runner.await_args.args[0]
    assert req1.prompt == "Focus on security.\nTask: Audit token parser\nReturn findings."
    assert req1.workspace == str(workspace)
    assert req1.mode == "readonly"
    assert req1.persona_id == "reviewer"
    assert req1.max_model_calls == 12

    # 2. Without "{prompt}" placeholder -> combines template + "\n\n" + prompt.
    saved_prefix = _extract_payload(
        await server.call_tool(
            "magnitude_save_workflow_preset",
            {
                "name": "Prefix Chat",
                "engine": "agent",
                "mode": "chat",
                "prompt_template": "Be concise.",
                "persona_id": "explainer",
                "max_model_calls": 7,
            },
        )
    )["preset"]
    res2 = _extract_payload(
        await server.call_tool(
            "magnitude_run_workflow_preset",
            {"preset_id": saved_prefix["id"], "prompt": "Explain closures."},
        )
    )
    assert res2["status"] == "completed"
    req2: AgentRunRequest = runner.await_args.args[0]
    assert req2.prompt == "Be concise.\n\nExplain closures."
    assert req2.mode == "chat"
    assert req2.persona_id == "explainer"
    assert req2.max_model_calls == 7

    # 3. deepagents and mcp_agent engines route cleanly with rendered prompt and auto_load.
    from magnitude_subagent import deepagents_adapter, mcp_agent_workflows

    monkeypatch.setattr(deepagents_adapter, "configured_runtime", lambda: tmp_path / "py")
    monkeypatch.setattr(
        deepagents_adapter,
        "run_deepagents_plan",
        AsyncMock(return_value=AgentRunResult(conversation_id="c-da", model="m1", text="da-plan")),
    )
    da_preset = _extract_payload(
        await server.call_tool(
            "magnitude_save_workflow_preset",
            {
                "name": "DA Plan",
                "engine": "deepagents",
                "mode": "chat",
                "prompt_template": "Plan: {prompt}",
            },
        )
    )["preset"]
    da_res = _extract_payload(
        await server.call_tool(
            "magnitude_run_workflow_preset",
            {"preset_id": da_preset["id"], "prompt": "Migrate DB", "auto_load": True},
        )
    )
    assert da_res["status"] == "completed"
    assert da_res["text"] == "da-plan"
    assert deepagents_adapter.run_deepagents_plan.await_args.args[0].prompt == "Plan: Migrate DB"

    monkeypatch.setattr(mcp_agent_workflows, "configured_runtime", lambda: tmp_path / "py")
    monkeypatch.setattr(
        mcp_agent_workflows,
        "run_review",
        AsyncMock(return_value=AgentRunResult(conversation_id="c-ma", model="m1", text="ma-review")),
    )
    ma_preset = _extract_payload(
        await server.call_tool(
            "magnitude_save_workflow_preset",
            {
                "name": "MA Review",
                "engine": "mcp_agent",
                "mode": "readonly",
                "prompt_template": "Review carefully.",
            },
        )
    )["preset"]
    ma_res = _extract_payload(
        await server.call_tool(
            "magnitude_run_workflow_preset",
            {"preset_id": ma_preset["id"], "prompt": "Check API diff", "auto_load": False},
        )
    )
    assert ma_res["status"] == "completed"
    assert ma_res["text"] == "ma-review"
    assert mcp_agent_workflows.run_review.await_args.args[0].prompt == "Review carefully.\n\nCheck API diff"


def test_seed_builtin_presets_is_idempotent(tmp_path: Path) -> None:
    store = WorkflowPresetStore(tmp_path / "workflow-presets.sqlite3")
    user_preset = store.save(
        name="User Custom Preset",
        engine="agent",
        mode="readonly",
        prompt_template="Check {prompt}",
        max_model_calls=10,
    )

    first_inserted = store.seed_builtin_presets()
    second_inserted = store.seed_builtin_presets()

    assert first_inserted == 1
    assert second_inserted == 0

    builtin = store.get("preset-builtin-agentic-pev")
    assert builtin is not None
    assert builtin["name"] == "Agentic Plan, Execute & Verify"
    assert builtin["engine"] == "agent"
    assert builtin["mode"] == "coding"
    assert builtin["persona_id"] is None
    assert builtin["max_model_calls"] == 40
    assert "{prompt}" in builtin["prompt_template"]
    for keyword in ("architect", "coder", "verifier"):
        assert keyword in builtin["prompt_template"].lower()

    assert store.get(user_preset["id"]) == user_preset


def test_create_server_seeds_builtin_preset_and_handles_sqlite_error(tmp_path: Path, monkeypatch) -> None:
    import sqlite3

    store = SessionStore(tmp_path / "state")
    create_server(session_store=store)
    preset_store = WorkflowPresetStore(store.save_dir / "workflow-presets.sqlite3")
    assert preset_store.get("preset-builtin-agentic-pev") is not None

    def _raise_sqlite_error(self) -> int:
        raise sqlite3.OperationalError("attempt to write a readonly database")

    monkeypatch.setattr(WorkflowPresetStore, "seed_builtin_presets", _raise_sqlite_error)
    server = create_server(session_store=SessionStore(tmp_path / "state2"))
    assert server is not None

