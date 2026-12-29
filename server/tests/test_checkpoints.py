"""Unit and MCP integration tests for bounded turn checkpoints and safe workspace rewind."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

from magnitude_subagent.agent_runner import SessionStore
from magnitude_subagent.checkpoints import (
    MAX_CHECKPOINT_FILE_BYTES,
    MAX_TOTAL_CHECKPOINT_CHARS,
    CheckpointStore,
)
from magnitude_subagent.main import create_server
from magnitude_subagent.policy_audit import PolicyAuditStore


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


def test_checkpoint_restores_modified_and_deletes_newly_created_files(tmp_path: Path) -> None:
    assert MAX_CHECKPOINT_FILE_BYTES == 2_000_000
    assert MAX_TOTAL_CHECKPOINT_CHARS == 64_000_000

    workspace = tmp_path / "ws"
    workspace.mkdir()
    existing = workspace / "app.py"
    existing.write_text("version = 1\n", encoding="utf-8")
    created_later = workspace / "sub" / "new_file.py"

    audit = PolicyAuditStore(tmp_path / "policy-audit.sqlite3")
    store = CheckpointStore(tmp_path / "checkpoints.sqlite3", policy_audit=audit)

    # Turn 1 checkpoint: app.py exists (v1), sub/new_file.py is missing.
    cp1 = store.create_checkpoint(
        str(workspace),
        ["app.py", "sub/new_file.py"],
        conversation_id="conv-1",
        label="turn-1",
    )
    assert cp1["text_count"] == 1
    assert cp1["missing_count"] == 1
    assert cp1["unkept_count"] == 0

    # Turn 1 mutates app.py and creates sub/new_file.py.
    existing.write_text("version = 2\n", encoding="utf-8")
    created_later.parent.mkdir(parents=True, exist_ok=True)
    created_later.write_text("created = True\n", encoding="utf-8")

    # Turn 2 checkpoint: app.py is now v2, extra.txt is missing.
    cp2 = store.create_checkpoint(
        str(workspace),
        ["app.py", "extra.txt"],
        conversation_id="conv-1",
        label="turn-2",
    )
    existing.write_text("version = 3\n", encoding="utf-8")
    extra = workspace / "extra.txt"
    extra.write_text("extra\n", encoding="utf-8")

    listed = store.list_checkpoints(str(workspace), conversation_id="conv-1")
    assert [c["id"] for c in listed] == [cp2["id"], cp1["id"]]

    # Dry run must not mutate disk or delete checkpoints.
    plan = store.rewind(cp1["id"], dry_run=True)
    assert plan["dry_run"] is True
    assert set(plan["restored"]) == {"app.py"}
    assert set(plan["deleted"]) == {"sub/new_file.py", "extra.txt"}
    assert existing.read_text(encoding="utf-8") == "version = 3\n"
    assert created_later.exists()
    assert extra.exists()
    assert len(store.list_checkpoints(str(workspace), conversation_id="conv-1")) == 2

    # Real rewind to cp1 must restore app.py to v1 (earliest pre-state) and delete both new files.
    result = store.rewind(cp1["id"], dry_run=False)
    assert result["dry_run"] is False
    assert set(result["restored"]) == {"app.py"}
    assert set(result["deleted"]) == {"sub/new_file.py", "extra.txt"}
    assert result["skipped"] == []
    assert existing.read_text(encoding="utf-8") == "version = 1\n"
    assert not created_later.exists()
    assert not extra.exists()
    assert store.list_checkpoints(str(workspace), conversation_id="conv-1") == []

    # Audit event recorded for rewind.
    events = audit.list_events(conversation_id="conv-1")
    assert len(events) == 1
    assert events[0]["decision"] == "allow"
    assert events[0]["rule"] == "checkpoint_rewind"


def test_marks_binary_and_oversized_files_unkept_without_crashing(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()

    ok_file = workspace / "ok.txt"
    ok_file.write_text("good\n", encoding="utf-8")

    nul_file = workspace / "with_nul.bin"
    nul_file.write_bytes(b"hello\x00world")

    bad_utf8 = workspace / "bad_utf8.bin"
    bad_utf8.write_bytes(b"\xff\xfe\xfd")

    big_file = workspace / "big.txt"
    big_file.write_text("a" * 200, encoding="utf-8")

    store = CheckpointStore(tmp_path / "checkpoints.sqlite3", max_file_bytes=100)
    cp = store.create_checkpoint(
        str(workspace),
        ["ok.txt", "with_nul.bin", "bad_utf8.bin", "big.txt"],
        label="mixed",
    )

    assert cp["text_count"] == 1
    assert cp["missing_count"] == 0
    assert cp["unkept_count"] == 3

    entries_by_path = {e["rel_path"]: e for e in cp["entries"]}
    assert entries_by_path["ok.txt"]["state_kind"] == "text"
    assert entries_by_path["with_nul.bin"]["state_kind"] == "unkept"
    assert entries_by_path["with_nul.bin"]["unkept_reason"] == "binary"
    assert entries_by_path["bad_utf8.bin"]["state_kind"] == "unkept"
    assert entries_by_path["bad_utf8.bin"]["unkept_reason"] == "binary"
    assert entries_by_path["big.txt"]["state_kind"] == "unkept"
    assert entries_by_path["big.txt"]["unkept_reason"] == "too_big"

    # Mutate all files and rewind -> ok.txt restored, unkept files skipped without clobbering.
    ok_file.write_text("changed\n", encoding="utf-8")
    big_file.write_text("b" * 250, encoding="utf-8")

    res = store.rewind(cp["id"])
    assert res["restored"] == ["ok.txt"]
    assert ok_file.read_text(encoding="utf-8") == "good\n"
    assert big_file.read_text(encoding="utf-8") == "b" * 250
    skipped_reasons = {item["rel_path"]: item["reason"] for item in res["skipped"]}
    assert skipped_reasons == {
        "with_nul.bin": "binary",
        "bad_utf8.bin": "binary",
        "big.txt": "too_big",
    }


def test_prunes_oldest_checkpoints_when_exceeding_total_char_cap(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    target = workspace / "data.txt"

    store = CheckpointStore(tmp_path / "checkpoints.sqlite3", max_total_chars=500)

    target.write_text("A" * 200, encoding="utf-8")
    cp1 = store.create_checkpoint(str(workspace), ["data.txt"], label="cp1")

    target.write_text("B" * 200, encoding="utf-8")
    cp2 = store.create_checkpoint(str(workspace), ["data.txt"], label="cp2")

    # Total is 400 <= 500, both remain.
    assert [c["id"] for c in store.list_checkpoints(str(workspace))] == [cp2["id"], cp1["id"]]

    # Adding 200 more chars -> 600 > 500 -> oldest (cp1) must be pruned FIFO.
    target.write_text("C" * 200, encoding="utf-8")
    cp3 = store.create_checkpoint(str(workspace), ["data.txt"], label="cp3")

    remaining = [c["id"] for c in store.list_checkpoints(str(workspace))]
    assert remaining == [cp3["id"], cp2["id"]]
    assert cp1["id"] not in remaining
    assert cp1["id"] in cp3["pruned_checkpoints"]

    with pytest.raises(KeyError):
        store.rewind(cp1["id"])


def test_rewind_rejects_planted_symlink_and_blocks_secret_paths(tmp_path: Path, monkeypatch) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_file = outside / "victim.txt"
    outside_file.write_text("do-not-touch\n", encoding="utf-8")

    store = CheckpointStore(tmp_path / "checkpoints.sqlite3")

    # 1. Secret paths must be rejected at create_checkpoint time.
    (workspace / ".env").write_text("SECRET=1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="secret"):
        store.create_checkpoint(str(workspace), [".env"])

    # 2. Existing junction/symlink inside workspace rejected at create_checkpoint time.
    linked_dir = workspace / "linked"
    _create_dir_link(outside, linked_dir)
    with pytest.raises(ValueError, match="symlink|junction|reparse"):
        store.create_checkpoint(str(workspace), ["linked/victim.txt"])

    # 3. Planted directory junction AFTER checkpoint creation must fail closed during rewind.
    sub = workspace / "sub"
    sub.mkdir()
    victim = sub / "victim.txt"
    victim.write_text("original\n", encoding="utf-8")
    safe = workspace / "safe.txt"
    safe.write_text("safe-v1\n", encoding="utf-8")

    cp = store.create_checkpoint(str(workspace), ["safe.txt", "sub/victim.txt"])
    safe.write_text("safe-v2\n", encoding="utf-8")
    victim.unlink()
    sub.rmdir()
    _create_dir_link(outside, sub)

    with pytest.raises(ValueError, match="symlink|junction|reparse"):
        store.rewind(cp["id"])

    # Outside file untouched and safe.txt not partially rewound (pre-validation failed closed).
    assert outside_file.read_text(encoding="utf-8") == "do-not-touch\n"
    assert safe.read_text(encoding="utf-8") == "safe-v2\n"

    # 4. Target file itself turned into a reparse point/symlink after checkpoint -> rejected on rewind.
    plain = workspace / "plain.txt"
    plain.write_text("v1\n", encoding="utf-8")
    cp_plain = store.create_checkpoint(str(workspace), ["plain.txt"])
    plain.write_text("v2\n", encoding="utf-8")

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
        if Path(path) == plain:
            if getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0) and hasattr(res, "st_file_attributes"):
                return FakeStat(res, mode=res.st_mode, attrs=res.st_file_attributes | reparse_flag)
            return FakeStat(res, mode=(res.st_mode & ~0o170000) | stat.S_IFLNK, attrs=0)
        return res

    monkeypatch.setattr(os, "lstat", fake_lstat)
    with pytest.raises(ValueError, match="symlink|junction|reparse"):
        store.rewind(cp_plain["id"])
    monkeypatch.undo()
    assert plain.read_text(encoding="utf-8") == "v2\n"


@pytest.mark.asyncio
async def test_mcp_checkpoint_tools_registered_and_record_audit(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    target = workspace / "module.py"
    target.write_text("x = 1\n", encoding="utf-8")

    server = create_server(session_store=SessionStore(tmp_path / "state"))
    tools = {t.name: t for t in await server.list_tools()}
    for name in (
        "magnitude_create_checkpoint",
        "magnitude_list_checkpoints",
        "magnitude_rewind_checkpoint",
    ):
        assert name in tools
        assert (tools[name].meta or {}) == {}

    # Secret path rejected through MCP tool
    bad = _extract_payload(
        await server.call_tool(
            "magnitude_create_checkpoint",
            {"workspace": str(workspace), "rel_paths": [".env"]},
        )
    )
    assert bad["status"] == "error"
    assert bad["error"] == "invalid_checkpoint"

    # Create checkpoint
    created = _extract_payload(
        await server.call_tool(
            "magnitude_create_checkpoint",
            {
                "workspace": str(workspace),
                "rel_paths": ["module.py", "added.py"],
                "conversation_id": "conv-mcp-1",
                "label": "before-edit",
            },
        )
    )
    assert created["status"] == "ok"
    cp_id = created["checkpoint"]["id"]

    # Mutate workspace
    target.write_text("x = 2\n", encoding="utf-8")
    added = workspace / "added.py"
    added.write_text("y = 3\n", encoding="utf-8")

    # List checkpoints
    listed = _extract_payload(
        await server.call_tool(
            "magnitude_list_checkpoints",
            {"workspace": str(workspace), "conversation_id": "conv-mcp-1"},
        )
    )
    assert listed["status"] == "ok"
    assert len(listed["checkpoints"]) == 1
    assert listed["checkpoints"][0]["id"] == cp_id

    # Dry-run rewind
    dry = _extract_payload(
        await server.call_tool(
            "magnitude_rewind_checkpoint",
            {"checkpoint_id": cp_id, "dry_run": True},
        )
    )
    assert dry["status"] == "ok"
    assert dry["rewind"]["dry_run"] is True
    assert target.read_text(encoding="utf-8") == "x = 2\n"
    assert added.exists()

    # Actual rewind
    rewound = _extract_payload(
        await server.call_tool(
            "magnitude_rewind_checkpoint",
            {"checkpoint_id": cp_id, "dry_run": False},
        )
    )
    assert rewound["status"] == "ok"
    assert rewound["rewind"]["dry_run"] is False
    assert target.read_text(encoding="utf-8") == "x = 1\n"
    assert not added.exists()

    # Unknown checkpoint after rewind
    missing = _extract_payload(
        await server.call_tool(
            "magnitude_rewind_checkpoint",
            {"checkpoint_id": cp_id},
        )
    )
    assert missing["status"] == "error"
    assert missing["error"] == "unknown_checkpoint"

    # Audit trail recorded checkpoint_rewind
    audit = _extract_payload(
        await server.call_tool(
            "magnitude_list_policy_audit",
            {"conversation_id": "conv-mcp-1", "limit": 10},
        )
    )
    assert audit["status"] == "ok"
    assert any(
        ev["rule"] == "checkpoint_rewind" and ev["decision"] == "allow"
        for ev in audit["events"]
    )


def test_checkpoint_and_rewind_reject_directory_targets_without_partial_mutation(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    existing_dir = workspace / "subdir"
    existing_dir.mkdir()

    store = CheckpointStore(tmp_path / "checkpoints.sqlite3")

    # 1. Directory target at create_checkpoint time must fail with ValueError (and in _snapshot_file).
    with pytest.raises(ValueError, match="directory"):
        store.create_checkpoint(str(workspace), ["subdir"])
    with pytest.raises(ValueError, match="directory"):
        store._snapshot_file(existing_dir)

    # 2. Missing path created as a directory before rewind must fail closed in pre-validation
    #    before any earlier sorted file ("a_first.txt") is mutated.
    first_file = workspace / "a_first.txt"
    first_file.write_text("v1\n", encoding="utf-8")
    cp = store.create_checkpoint(str(workspace), ["a_first.txt", "z_becomes_dir"])

    first_file.write_text("v2\n", encoding="utf-8")
    became_dir = workspace / "z_becomes_dir"
    became_dir.mkdir()

    with pytest.raises(ValueError, match="directory"):
        store.rewind(cp["id"])

    # Earlier file must remain untouched and checkpoint must still exist.
    assert first_file.read_text(encoding="utf-8") == "v2\n"
    assert became_dir.is_dir()
    assert len(store.list_checkpoints(str(workspace))) == 1

