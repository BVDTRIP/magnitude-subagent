"""Unit and MCP integration tests for staged workspace changes with stale-file protection."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from magnitude_subagent.agent_runner import SessionStore
from magnitude_subagent.main import create_server
from magnitude_subagent.staged_changes import StagedChangeStore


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


def test_stage_returns_diff_and_base_sha256_without_modifying_disk(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    target = workspace / "hello.txt"
    original = "line 1\nline 2\n"
    target.write_text(original, encoding="utf-8", newline="\n")

    store = StagedChangeStore(tmp_path / "state" / "staged-changes.sqlite3")
    record = store.stage(str(workspace), "hello.txt", "line 1\nline 2 updated\n")

    assert record["id"]
    assert record["rel_path"] == "hello.txt"
    assert record["base_sha256"] == hashlib.sha256(original.encode("utf-8")).hexdigest()
    assert record["status"] == "staged"
    assert "--- a/hello.txt" in record["diff"]
    assert "+++ b/hello.txt" in record["diff"]
    assert "-line 2" in record["diff"]
    assert "+line 2 updated" in record["diff"]
    assert target.read_text(encoding="utf-8") == original


def test_apply_writes_new_content_when_base_sha256_matches_and_marks_applied(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    target = workspace / "sub" / "note.txt"
    target.parent.mkdir()
    target.write_text("before\n", encoding="utf-8")

    db_path = tmp_path / "state" / "staged-changes.sqlite3"
    store = StagedChangeStore(db_path)
    staged = store.stage(str(workspace), "sub/note.txt", "after\n")

    # Reload from a fresh instance to verify SQLite durability.
    reloaded = StagedChangeStore(db_path)
    applied = reloaded.apply(staged["id"])

    assert applied["id"] == staged["id"]
    assert applied["status"] == "applied"
    assert target.read_text(encoding="utf-8") == "after\n"
    assert reloaded.list(str(workspace)) == []
    with pytest.raises(ValueError, match="already"):
        reloaded.apply(staged["id"])


def test_apply_rejects_stale_file_conflict_and_leaves_disk_untouched(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    target = workspace / "config.txt"
    target.write_text("v1\n", encoding="utf-8")

    store = StagedChangeStore(tmp_path / "staged-changes.sqlite3")
    staged = store.stage(str(workspace), "config.txt", "v2\n")

    # External modification occurs between stage() and apply().
    target.write_text("v1-external-edit\n", encoding="utf-8")

    with pytest.raises(ValueError, match=r"^stale_file:"):
        store.apply(staged["id"])

    assert target.read_text(encoding="utf-8") == "v1-external-edit\n"


def test_stage_rejects_path_traversal_and_outside_absolute_paths_before_io(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret\n", encoding="utf-8")

    store = StagedChangeStore(tmp_path / "staged-changes.sqlite3")

    for bad_path in ("../outside.txt", str(outside), str(workspace / "inside.txt"), "", "   "):
        with pytest.raises(ValueError):
            store.stage(str(workspace), bad_path, "overwritten\n")

    assert outside.read_text(encoding="utf-8") == "secret\n"
    assert store.list(str(workspace)) == []


def test_discard_removes_staged_change_without_touching_disk(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    target = workspace / "keep.txt"
    target.write_text("original\n", encoding="utf-8")

    store = StagedChangeStore(tmp_path / "staged-changes.sqlite3")
    staged = store.stage(str(workspace), "keep.txt", "replacement\n")

    assert store.discard(staged["id"]) is True
    assert store.discard(staged["id"]) is False
    assert target.read_text(encoding="utf-8") == "original\n"
    assert store.list(str(workspace)) == []


@pytest.mark.asyncio
async def test_mcp_staged_change_tools_and_policy_audit(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    target = workspace / "app.py"
    target.write_text("x = 1\n", encoding="utf-8")

    state_dir = tmp_path / "state"
    server = create_server(session_store=SessionStore(state_dir))

    # Traversal rejected via MCP tool
    bad = _extract_payload(
        await server.call_tool(
            "magnitude_stage_change",
            {"workspace": str(workspace), "rel_path": "../escape.txt", "new_content": "bad"},
        )
    )
    assert bad["status"] == "error"

    # Stage & apply
    staged = _extract_payload(
        await server.call_tool(
            "magnitude_stage_change",
            {"workspace": str(workspace), "rel_path": "app.py", "new_content": "x = 2\n"},
        )
    )
    assert staged["status"] == "ok"
    change_id = staged["change"]["id"]
    assert target.read_text(encoding="utf-8") == "x = 1\n"

    applied = _extract_payload(
        await server.call_tool("magnitude_apply_staged_change", {"change_id": change_id})
    )
    assert applied["status"] == "ok"
    assert applied["change"]["status"] == "applied"
    assert target.read_text(encoding="utf-8") == "x = 2\n"

    # Stage another, modify on disk -> stale_file error, then discard
    staged2 = _extract_payload(
        await server.call_tool(
            "magnitude_stage_change",
            {"workspace": str(workspace), "rel_path": "app.py", "new_content": "x = 3\n"},
        )
    )
    change_id2 = staged2["change"]["id"]
    target.write_text("x = 99\n", encoding="utf-8")

    stale = _extract_payload(
        await server.call_tool("magnitude_apply_staged_change", {"change_id": change_id2})
    )
    assert stale["status"] == "error"
    assert stale["error"] == "stale_file"
    assert target.read_text(encoding="utf-8") == "x = 99\n"

    discarded = _extract_payload(
        await server.call_tool("magnitude_discard_staged_change", {"change_id": change_id2})
    )
    assert discarded["status"] == "ok"
    assert discarded["discarded"] is True

    audit = _extract_payload(await server.call_tool("magnitude_list_policy_audit", {"limit": 10}))
    assert audit["status"] == "ok"
    tools_recorded = [event["tool_name"] for event in audit["events"]]
    assert "magnitude_apply_staged_change" in tools_recorded
    assert "magnitude_discard_staged_change" in tools_recorded
