"""Unit tests for the shared policy decision contract and durable audit trail."""

from __future__ import annotations

from pathlib import Path

from magnitude_subagent.policy_audit import PolicyAuditStore, evaluate_tool_policy


def test_evaluate_tool_policy_denies_shell_when_disabled_or_destructive() -> None:
    denied_mode = evaluate_tool_policy("run_command", {"command": "dir"}, mode="readonly", allow_shell=True, route="cli")
    assert denied_mode.decision == "deny"
    assert denied_mode.rule == "deny_shell_disabled"

    denied_flag = evaluate_tool_policy("run_command", {"command": "dir"}, mode="coding", allow_shell=False, route="mcp")
    assert denied_flag.decision == "deny"
    assert denied_flag.rule == "deny_shell_disabled"

    denied_destructive = evaluate_tool_policy(
        "run_command", {"command": "rm -rf /"}, mode="coding", allow_shell=True, route="sdk_tool"
    )
    assert denied_destructive.decision == "deny"
    assert denied_destructive.rule == "deny_destructive_shell"

    allowed = evaluate_tool_policy("run_command", {"command": "dir"}, mode="coding", allow_shell=True, route="sdk_tool")
    assert allowed.decision == "allow"
    assert allowed.rule == "allow_shell_sandbox"


def test_evaluate_tool_policy_enforces_chat_readonly_and_web_caps() -> None:
    assert evaluate_tool_policy("read_file", mode="chat").rule == "deny_chat_mode"
    assert evaluate_tool_policy("write_file", mode="chat").rule == "deny_chat_mode"
    assert evaluate_tool_policy("write_file", mode="readonly").rule == "deny_readonly_mode"
    assert evaluate_tool_policy("read_file", mode="readonly").decision == "allow"
    assert evaluate_tool_policy("search_web", mode="coding", allow_web=False).rule == "deny_web_disabled"
    assert evaluate_tool_policy("search_web", mode="coding", allow_web=True).decision == "allow"


def test_policy_audit_store_persists_across_instances_and_filters(tmp_path: Path) -> None:
    db_path = tmp_path / "policy_audit.db"
    store1 = PolicyAuditStore(db_path)
    d1 = evaluate_tool_policy("run_command", {"command": "rm -rf /"}, mode="coding", allow_shell=True, route="mcp")
    d2 = evaluate_tool_policy("write_file", mode="readonly", route="child_subagent")

    rec1 = store1.record(d1, conversation_id="conv-1")
    rec2 = store1.record(d2, conversation_id="conv-2")
    assert rec1["id"] < rec2["id"]

    # Reload from a fresh store instance to verify durability.
    store2 = PolicyAuditStore(db_path)
    all_events = store2.list_events(limit=10)
    assert len(all_events) == 2
    assert all_events[0]["conversation_id"] == "conv-2"
    assert all_events[0]["rule"] == "deny_readonly_mode"
    assert all_events[1]["conversation_id"] == "conv-1"
    assert all_events[1]["rule"] == "deny_destructive_shell"

    filtered = store2.list_events(conversation_id="conv-1", limit=10)
    assert len(filtered) == 1
    assert filtered[0]["tool_name"] == "run_command"
