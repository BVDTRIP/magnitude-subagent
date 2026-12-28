"""Unit and MCP integration tests for staged workspace changes with stale-file protection."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
from pathlib import Path

import pytest

from magnitude_subagent.agent_runner import SessionStore
from magnitude_subagent.main import create_server
from magnitude_subagent.staged_changes import StagedChangeStore


def _create_dir_link(target: Path, link: Path) -> None:
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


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


def test_stage_and_apply_reject_symlinks_junctions_and_reparse_points(tmp_path: Path, monkeypatch) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret\n", encoding="utf-8")

    # 1. Workspace root itself is a junction/symlink -> rejected in stage().
    ws_link = tmp_path / "ws_link"
    _create_dir_link(outside, ws_link)
    store = StagedChangeStore(tmp_path / "staged-changes.sqlite3")
    with pytest.raises(ValueError, match="symlink|junction|reparse"):
        store.stage(str(ws_link), "secret.txt", "pwned\n")

    # 2. Existing directory component inside workspace is a junction/symlink -> rejected in stage().
    workspace = tmp_path / "ws"
    workspace.mkdir()
    sub_link = workspace / "linked_dir"
    _create_dir_link(outside, sub_link)
    with pytest.raises(ValueError, match="symlink|junction|reparse"):
        store.stage(str(workspace), "linked_dir/secret.txt", "pwned\n")

    # 3. Component replaced by a junction/symlink AFTER stage() -> rejected in apply().
    real_dir = workspace / "sub"
    real_dir.mkdir()
    target = real_dir / "note.txt"
    target.write_text("v1\n", encoding="utf-8")
    staged = store.stage(str(workspace), "sub/note.txt", "v2\n")
    target.unlink()
    real_dir.rmdir()
    _create_dir_link(outside, real_dir)
    with pytest.raises(ValueError, match="symlink|junction|reparse"):
        store.apply(staged["id"])
    assert (outside / "secret.txt").read_text(encoding="utf-8") == "secret\n"

    # 4. Target file itself has FILE_ATTRIBUTE_REPARSE_POINT / S_ISLNK -> rejected in stage() & apply().
    file_target = workspace / "plain.txt"
    file_target.write_text("safe\n", encoding="utf-8")
    staged_file = store.stage(str(workspace), "plain.txt", "updated\n")

    real_lstat = os.lstat

    class FakeStat:
        def __init__(self, orig, *, mode: int, attrs: int) -> None:
            self.st_mode = mode
            self.st_file_attributes = attrs
            self._orig = orig

        def __getattr__(self, name: str):
            return getattr(self._orig, name)

    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)

    def fake_lstat(path, *args, **kwargs):
        res = real_lstat(path, *args, **kwargs)
        if Path(path) == file_target:
            if getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0) and hasattr(res, "st_file_attributes"):
                return FakeStat(res, mode=res.st_mode, attrs=res.st_file_attributes | reparse_flag)
            return FakeStat(res, mode=(res.st_mode & ~0o170000) | stat.S_IFLNK, attrs=0)
        return res

    monkeypatch.setattr(os, "lstat", fake_lstat)
    with pytest.raises(ValueError, match="symlink|junction|reparse"):
        store.stage(str(workspace), "plain.txt", "blocked\n")
    with pytest.raises(ValueError, match="symlink|junction|reparse"):
        store.apply(staged_file["id"])
    monkeypatch.undo()
    assert file_target.read_text(encoding="utf-8") == "safe\n"


def test_apply_writes_atomically_via_temp_file_and_cleans_up_on_error(tmp_path: Path, monkeypatch) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    target = workspace / "config.txt"
    target.write_text("v1\n", encoding="utf-8")

    store = StagedChangeStore(tmp_path / "staged-changes.sqlite3")
    staged = store.stage(str(workspace), "config.txt", "v2\n")

    real_replace = os.replace
    seen_srcs: list[Path] = []

    def failing_replace(src, dst):
        seen_srcs.append(Path(src))
        raise OSError("simulated replace failure")

    monkeypatch.setattr(os, "replace", failing_replace)
    with pytest.raises(OSError, match="simulated replace failure"):
        store.apply(staged["id"])
    monkeypatch.undo()

    assert len(seen_srcs) == 1
    assert seen_srcs[0].parent == target.parent
    assert target.read_text(encoding="utf-8") == "v1\n"
    assert list(target.parent.iterdir()) == [target]

    # Now succeed and confirm os.replace was used from target.parent with zero leftover temp files.
    replace_calls: list[tuple[Path, Path]] = []

    def tracking_replace(src, dst):
        replace_calls.append((Path(src), Path(dst)))
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", tracking_replace)
    applied = store.apply(staged["id"])
    assert applied["status"] == "applied"
    assert len(replace_calls) == 1
    assert replace_calls[0][0].parent == target.parent
    assert replace_calls[0][1] == target
    assert target.read_text(encoding="utf-8") == "v2\n"
    assert list(target.parent.iterdir()) == [target]


@pytest.mark.asyncio
async def test_mcp_list_staged_changes_filters_workspace_and_status(tmp_path: Path) -> None:
    ws1 = tmp_path / "ws1"
    ws2 = tmp_path / "ws2"
    ws1.mkdir()
    ws2.mkdir()
    (ws1 / "a.py").write_text("a = 1\n", encoding="utf-8")
    (ws1 / "b.py").write_text("b = 1\n", encoding="utf-8")
    (ws2 / "c.py").write_text("c = 1\n", encoding="utf-8")

    server = create_server(session_store=SessionStore(tmp_path / "state"))
    s_a = _extract_payload(await server.call_tool("magnitude_stage_change", {
        "workspace": str(ws1), "rel_path": "a.py", "new_content": "a = 2\n",
    }))["change"]
    s_b = _extract_payload(await server.call_tool("magnitude_stage_change", {
        "workspace": str(ws1), "rel_path": "b.py", "new_content": "b = 2\n",
    }))["change"]
    s_c = _extract_payload(await server.call_tool("magnitude_stage_change", {
        "workspace": str(ws2), "rel_path": "c.py", "new_content": "c = 2\n",
    }))["change"]
    await server.call_tool("magnitude_apply_staged_change", {"change_id": s_a["id"]})

    all_staged = _extract_payload(await server.call_tool("magnitude_list_staged_changes", {}))
    assert all_staged["status"] == "ok"
    assert {c["id"] for c in all_staged["changes"]} == {s_b["id"], s_c["id"]}

    ws1_staged = _extract_payload(await server.call_tool("magnitude_list_staged_changes", {
        "workspace": str(ws1),
    }))
    assert [c["id"] for c in ws1_staged["changes"]] == [s_b["id"]]

    ws1_applied = _extract_payload(await server.call_tool("magnitude_list_staged_changes", {
        "workspace": str(ws1), "status": "applied",
    }))
    assert [c["id"] for c in ws1_applied["changes"]] == [s_a["id"]]

    ws1_all = _extract_payload(await server.call_tool("magnitude_list_staged_changes", {
        "workspace": str(ws1), "status": "all",
    }))
    assert {c["id"] for c in ws1_all["changes"]} == {s_a["id"], s_b["id"]}

    bad = _extract_payload(await server.call_tool("magnitude_list_staged_changes", {
        "workspace": "relative/path",
    }))
    assert bad["status"] == "error"
    assert bad["error"] == "invalid_staged_change"


def test_concurrent_apply_single_winner_no_clobber(tmp_path: Path, monkeypatch) -> None:
    import threading
    import time

    workspace = tmp_path / "ws"
    workspace.mkdir()
    target = workspace / "shared.txt"
    target.write_text("original\n", encoding="utf-8")

    store = StagedChangeStore(tmp_path / "staged-changes.sqlite3")
    staged = store.stage(str(workspace), "shared.txt", "updated\n")

    real_replace = os.replace

    def slow_replace(src, dst):
        time.sleep(0.05)
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", slow_replace)

    barrier = threading.Barrier(2)
    results: list[dict] = []
    errors: list[Exception] = []
    lock = threading.Lock()

    def worker() -> None:
        barrier.wait()
        try:
            res = store.apply(staged["id"])
            with lock:
                results.append(res)
        except Exception as exc:
            with lock:
                errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)

    assert len(results) == 1
    assert results[0]["status"] == "applied"
    assert len(errors) == 1
    assert isinstance(errors[0], ValueError)
    assert "already_applied" in str(errors[0])
    assert target.read_text(encoding="utf-8") == "updated\n"


@pytest.mark.asyncio
async def test_policy_audit_sqlite_errors_do_not_break_staged_tools(tmp_path: Path, monkeypatch) -> None:
    import sqlite3
    from magnitude_subagent.policy_audit import PolicyAuditStore

    workspace = tmp_path / "ws"
    workspace.mkdir()
    target = workspace / "a.txt"
    target.write_text("v1\n", encoding="utf-8")

    server = create_server(session_store=SessionStore(tmp_path / "state"))
    staged = _extract_payload(
        await server.call_tool(
            "magnitude_stage_change",
            {"workspace": str(workspace), "rel_path": "a.txt", "new_content": "v2\n"},
        )
    )
    change_id = staged["change"]["id"]

    def boom(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(PolicyAuditStore, "list_events", boom)
    monkeypatch.setattr(PolicyAuditStore, "record", boom)

    listed = _extract_payload(await server.call_tool("magnitude_list_policy_audit", {"limit": 5}))
    assert listed["status"] == "error"
    assert listed["error"] == "policy_audit_unavailable"

    applied = _extract_payload(await server.call_tool("magnitude_apply_staged_change", {"change_id": change_id}))
    assert applied["status"] == "ok"
    assert applied["change"]["status"] == "applied"
    assert target.read_text(encoding="utf-8") == "v2\n"
