"""Unit and MCP integration tests for the fail-closed interactive approval queue."""

from __future__ import annotations

from contextlib import closing
import json
import sqlite3
from pathlib import Path

import pytest

from magnitude_subagent.agent_runner import SessionStore
from magnitude_subagent.approval_queue import ApprovalQueueStore
from magnitude_subagent.main import create_server


def _extract_payload(call_result) -> dict:
    """Normalize MCPServer.call_tool return value into a Python dict."""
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


def test_request_and_list_pending_filters_by_conversation(tmp_path: Path) -> None:
    db_path = tmp_path / "approval-queue.sqlite3"
    store = ApprovalQueueStore(db_path)

    r1 = store.request(
        "write_file",
        '{"path": "a.py"}',
        conversation_id="conv-1",
        ttl_seconds=0,  # clamped to 1
        now=1000,
    )
    r2 = store.request(
        "run_command",
        '{"command": "pytest"}',
        conversation_id="conv-2",
        ttl_seconds=99999,  # clamped to 3600
        now=1001,
    )
    r3 = store.request(
        "edit_file",
        '{"path": "b.py"}',
        conversation_id="conv-1",
        ttl_seconds=120,
        now=1002,
    )

    assert r1["id"].startswith("appr-")
    assert r1["status"] == "pending"
    assert r1["created_at"] == 1000
    assert r1["expires_at"] == 1001
    assert r2["expires_at"] == 1001 + 3600
    assert r3["expires_at"] == 1122

    # Reload from a fresh instance to verify SQLite durability.
    reloaded = ApprovalQueueStore(db_path)
    all_pending = reloaded.list_pending(now=1000)
    assert [row["id"] for row in all_pending] == [r1["id"], r2["id"], r3["id"]]

    conv1_pending = reloaded.list_pending(conversation_id="conv-1", now=1000)
    assert [row["id"] for row in conv1_pending] == [r1["id"], r3["id"]]

    conv2_pending = reloaded.list_pending(conversation_id="conv-2", now=1000)
    assert [row["id"] for row in conv2_pending] == [r2["id"]]


def test_approve_once_rejects_second_decide(tmp_path: Path) -> None:
    store = ApprovalQueueStore(tmp_path / "approval-queue.sqlite3")
    req = store.request("write_file", "overwrite config.json", conversation_id="conv-a", ttl_seconds=60, now=2000)

    approved = store.decide(req["id"], "approve", reason="looks safe", now=2010)
    assert approved["status"] == "approved"
    assert approved["reason"] == "looks safe"
    assert approved["decided_at"] == 2010
    assert store.list_pending(now=2010) == []

    with pytest.raises(ValueError, match="approval_already_decided"):
        store.decide(req["id"], "approve", now=2011)

    with pytest.raises(ValueError, match="approval_already_decided"):
        store.decide(req["id"], "deny", now=2012)

    with pytest.raises(KeyError):
        store.decide("appr-missing", "approve", now=2012)


def test_deny_records_denied_status_and_audit(tmp_path: Path) -> None:
    store = ApprovalQueueStore(tmp_path / "approval-queue.sqlite3")
    req = store.request("run_command", "rm -rf build", conversation_id="conv-deny", ttl_seconds=120, now=3000)

    denied = store.decide(req["id"], "deny", reason="unsafe shell command", now=3005)
    assert denied["status"] == "denied"
    assert denied["reason"] == "unsafe shell command"
    assert denied["decided_at"] == 3005
    assert store.list_pending(conversation_id="conv-deny", now=3005) == []

    with pytest.raises(ValueError, match="approval_already_decided"):
        store.decide(req["id"], "approve", now=3006)


def test_expired_approval_fails_closed_on_late_approve(tmp_path: Path) -> None:
    store = ApprovalQueueStore(tmp_path / "approval-queue.sqlite3")
    req = store.request("delete_file", "secret.txt", conversation_id="conv-exp", ttl_seconds=30, now=4000)
    assert req["expires_at"] == 4030

    # Exactly at expires_at (<= current_time), request is expired fail-closed.
    with pytest.raises(ValueError, match="approval_expired"):
        store.decide(req["id"], "approve", now=4030)

    # Confirm persisted status is "expired" and not listed as pending.
    assert store.list_pending(now=4030) == []
    with closing(sqlite3.connect(store.path)) as conn:
        status = conn.execute(
            "SELECT status, decided_at FROM approval_requests WHERE id = ?",
            (req["id"],),
        ).fetchone()
    assert status == ("expired", None)


@pytest.mark.asyncio
async def test_mcp_approval_tools_registered_and_record_audit(tmp_path: Path, capsys) -> None:
    session_dir = tmp_path / "sessions"
    server = create_server(session_store=SessionStore(session_dir))
    tools = {t.name: t for t in await server.list_tools()}
    assert "magnitude_list_pending_approvals" in tools
    assert "magnitude_decide_approval" in tools
    assert (tools["magnitude_list_pending_approvals"].meta or {}) == {}
    assert (tools["magnitude_decide_approval"].meta or {}) == {}

    queue = ApprovalQueueStore(session_dir / "approval-queue.sqlite3")
    r_approve = queue.request("write_file", "src/app.py", conversation_id="conv-mcp-1", ttl_seconds=300, now=10_000_000_000)
    r_deny = queue.request("run_command", "pytest -q", conversation_id="conv-mcp-2", ttl_seconds=300, now=10_000_000_000)
    r_expired = queue.request("delete_file", "old.py", conversation_id="conv-mcp-3", ttl_seconds=10, now=100)

    listed_all = _extract_payload(await server.call_tool("magnitude_list_pending_approvals", {}))
    assert listed_all["status"] == "ok"
    # r_expired was created at now=100 with ttl=10, so wall-clock list_pending expires it automatically.
    assert [row["id"] for row in listed_all["approvals"]] == [r_approve["id"], r_deny["id"]]

    listed_c1 = _extract_payload(
        await server.call_tool("magnitude_list_pending_approvals", {"conversation_id": "conv-mcp-1"})
    )
    assert [row["id"] for row in listed_c1["approvals"]] == [r_approve["id"]]

    approved = _extract_payload(
        await server.call_tool(
            "magnitude_decide_approval",
            {"request_id": r_approve["id"], "decision": "approve", "reason": "verified diff"},
        )
    )
    assert approved["status"] == "ok"
    assert approved["approval"]["status"] == "approved"

    denied = _extract_payload(
        await server.call_tool(
            "magnitude_decide_approval",
            {"request_id": r_deny["id"], "decision": "deny", "reason": "blocked by operator"},
        )
    )
    assert denied["status"] == "ok"
    assert denied["approval"]["status"] == "denied"

    expired_res = _extract_payload(
        await server.call_tool(
            "magnitude_decide_approval",
            {"request_id": r_expired["id"], "decision": "approve"},
        )
    )
    assert expired_res["status"] == "error"
    assert expired_res["error"] == "approval_expired"

    missing_res = _extract_payload(
        await server.call_tool(
            "magnitude_decide_approval",
            {"request_id": "appr-does-not-exist", "decision": "approve"},
        )
    )
    assert missing_res["status"] == "error"
    assert missing_res["error"] == "unknown_approval_request"

    audit = _extract_payload(await server.call_tool("magnitude_list_policy_audit", {"limit": 10}))
    assert audit["status"] == "ok"
    by_rule = {ev["rule"]: ev for ev in audit["events"]}
    assert by_rule["approval_queue_approved"]["decision"] == "allow"
    assert by_rule["approval_queue_approved"]["route"] == "approval_queue"
    assert by_rule["approval_queue_approved"]["conversation_id"] == "conv-mcp-1"
    assert by_rule["approval_queue_approved"]["tool_name"] == "write_file"

    assert by_rule["approval_queue_denied"]["decision"] == "deny"
    assert by_rule["approval_queue_denied"]["route"] == "approval_queue"
    assert by_rule["approval_queue_denied"]["conversation_id"] == "conv-mcp-2"
    assert by_rule["approval_queue_denied"]["tool_name"] == "run_command"

    assert by_rule["approval_queue_expired"]["decision"] == "deny"
    assert by_rule["approval_queue_expired"]["route"] == "approval_queue"
    assert by_rule["approval_queue_expired"]["conversation_id"] == "conv-mcp-3"
    assert by_rule["approval_queue_expired"]["tool_name"] == "delete_file"

    assert capsys.readouterr().out == ""
