"""Unit and MCP integration tests for declarative workflow presets."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from magnitude_subagent.agent_runner import SessionStore
from magnitude_subagent.main import create_server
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
    assert initial == {"status": "ok", "presets": []}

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
    assert listed == {"status": "ok", "presets": [preset]}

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
    assert after == {"status": "ok", "presets": []}
