"""Unit tests for the shared policy decision contract and durable audit trail."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from magnitude_subagent.agent_runner import AgentRunRequest, SessionStore, run_agent_turn
from magnitude_subagent.policy_audit import (
    PolicyAuditStore,
    PermissionLevel,
    evaluate_tool_policy,
    resolve_permission_level,
)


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


@pytest.mark.asyncio
async def test_run_agent_turn_records_policy_audit_event(tmp_path: Path) -> None:
    from google.antigravity.types import ToolCall, ToolResult

    class FakeChunkResponse:
        @property
        async def chunks(self):
            yield ToolCall(id="tc1", name="run_command", args={"command": "dir"})
            await self.hook.run(None, ToolResult(id="tc1", name="run_command", error="denied by policy"))
            await self.hook.run(None, SimpleNamespace(id="tc2", name=None, error=None, exception=None))

        async def text(self) -> str:
            return "Done."

    class FakeAgent:
        def __init__(self, config):
            self.config = config
            self.conversation_id = "conv-audit-1"
            self.hooks = config.hooks or []

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def chat(self, prompt: str):
            response = FakeChunkResponse()
            response.hook = self.hooks[0]
            return response

    store = SessionStore(tmp_path / "sessions")
    audit_db = tmp_path / "policy_audit.sqlite3"
    audit = PolicyAuditStore(audit_db)
    req = AgentRunRequest(
        prompt="test audit",
        model="m1",
        base_url="http://127.0.0.1:10100/inference/v1",
        workspace=str(tmp_path),
        mode="readonly",
    )

    result = await run_agent_turn(req, store, agent_factory=FakeAgent, policy_audit=audit)
    assert result.tool_calls == [
        {"name": "run_command", "args": {"command": "dir"}, "status": "error"},
    ]

    reloaded = PolicyAuditStore(audit_db)
    events = reloaded.list_events(conversation_id="conv-audit-1", limit=10)
    assert len(events) == 2
    by_tool = {e["tool_name"]: e for e in events}
    assert set(by_tool.keys()) == {"run_command", "unknown"}
    assert by_tool["run_command"]["decision"] == "deny"
    assert by_tool["run_command"]["rule"] == "deny_shell_disabled"
    assert by_tool["run_command"]["route"] == "sdk_tool"
    assert by_tool["run_command"]["mode"] == "readonly"
    assert by_tool["unknown"]["decision"] == "deny"
    assert by_tool["unknown"]["rule"] == "deny_unknown_tool"


def test_resolve_permission_level_returns_deny_for_policy_denied_tools() -> None:
    assert resolve_permission_level("run_command", {"command": "dir"}, mode="readonly", allow_shell=True) == "deny"
    assert resolve_permission_level("run_command", {"command": "dir"}, mode="chat", allow_shell=True) == "deny"
    assert resolve_permission_level("run_command", {"command": "dir"}, mode="coding", allow_shell=False) == "deny"
    assert resolve_permission_level("run_command", {"command": "rm -rf /"}, mode="coding", allow_shell=True) == "deny"
    assert resolve_permission_level("write_file", mode="readonly") == "deny"
    assert resolve_permission_level("write_file", mode="chat") == "deny"
    assert resolve_permission_level("read_file", mode="chat") == "deny"
    assert resolve_permission_level("search_web", mode="coding", allow_web=False) == "deny"


def test_resolve_permission_level_returns_allow_for_readonly_and_web_tools() -> None:
    for tool in ("read_file", "list_dir", "grep_search"):
        assert resolve_permission_level(tool, mode="readonly") == "allow"
        assert resolve_permission_level(tool, mode="coding") == "allow"
    assert resolve_permission_level("search_web", mode="coding", allow_web=True) == "allow"


def test_resolve_permission_level_returns_ask_for_permitted_mutating_and_shell_tools() -> None:
    for tool in ("write_file", "edit_file", "delete_file"):
        level: PermissionLevel = resolve_permission_level(tool, mode="coding")
        assert level == "ask"
    assert resolve_permission_level(" run_command ", {"command": "dir"}, mode="coding", allow_shell=True) == "ask"


def test_unknown_sdk_tool_denied_in_chat_and_readonly() -> None:
    readonly_decision = evaluate_tool_policy(
        "unknown_exec", {}, mode="readonly", allow_shell=False, allow_web=False
    )
    assert readonly_decision.decision == "deny"
    assert readonly_decision.rule == "deny_unknown_tool"

    chat_decision = evaluate_tool_policy(
        "unknown_exec", {}, mode="chat", allow_shell=False, allow_web=False
    )
    assert chat_decision.decision == "deny"
    assert chat_decision.rule == "deny_unknown_tool"


def test_unknown_sdk_tool_in_coding_requires_ask() -> None:
    decision = evaluate_tool_policy(
        "unknown_exec", {}, mode="coding", allow_shell=False, allow_web=False
    )
    assert decision.decision == "allow"
    assert decision.rule == "allow_unknown_coding_tool"
    assert resolve_permission_level("unknown_exec", decision) == "ask"
    assert (
        resolve_permission_level("unknown_exec", {}, mode="coding", allow_shell=False, allow_web=False)
        == "ask"
    )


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


@pytest.mark.asyncio
async def test_run_agent_turn_survives_policy_audit_sqlite_error(tmp_path: Path, monkeypatch) -> None:
    import sqlite3
    from google.antigravity.types import ToolResult

    class FakeChunkResponse:
        @property
        async def chunks(self):
            await self.hook.run(None, ToolResult(id="tc1", name="view_file"))
            if False:
                yield None

        async def text(self) -> str:
            return "Still finished."

    class FakeAgent:
        def __init__(self, config):
            self.conversation_id = "conv-audit-err"
            self.hooks = config.hooks or []

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def chat(self, prompt: str):
            response = FakeChunkResponse()
            response.hook = self.hooks[0]
            return response

    audit = PolicyAuditStore(tmp_path / "policy_audit.sqlite3")

    def boom(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(audit, "record", boom)
    store = SessionStore(tmp_path / "sessions")
    req = AgentRunRequest(prompt="hi", model="m1", base_url="http://127.0.0.1:10100/inference/v1", mode="chat")
    result = await run_agent_turn(req, store, agent_factory=FakeAgent, policy_audit=audit)
    assert result.text == "Still finished."


def test_policy_codemode_readonly_vs_execute() -> None:
    readonly_tools = (
        "magnitude_search_capabilities",
        "magnitude_get_capability_details",
        "magnitude_orchestrate_turn",
        "search_capabilities",
        "get_capability_details",
        "get_execution_status",
    )
    for tool in readonly_tools:
        ro_decision = evaluate_tool_policy(tool, mode="readonly")
        assert ro_decision.decision == "allow"
        assert resolve_permission_level(tool, ro_decision) == "allow"

        coding_decision = evaluate_tool_policy(tool, mode="coding")
        assert coding_decision.decision == "allow"
        assert resolve_permission_level(tool, coding_decision) == "allow"

        chat_decision = evaluate_tool_policy(tool, mode="chat")
        assert chat_decision.decision == "deny"
        assert chat_decision.rule == "deny_chat_mode"
        assert resolve_permission_level(tool, chat_decision) == "deny"

    for mutating_tool in ("magnitude_execute_capability", "execute"):
        ro_decision = evaluate_tool_policy(mutating_tool, mode="readonly")
        assert ro_decision.decision == "deny"
        assert ro_decision.rule == "deny_readonly_mode"
        assert resolve_permission_level(mutating_tool, ro_decision) == "deny"

        chat_decision = evaluate_tool_policy(mutating_tool, mode="chat")
        assert chat_decision.decision == "deny"
        assert chat_decision.rule == "deny_chat_mode"
        assert resolve_permission_level(mutating_tool, chat_decision) == "deny"

        coding_decision = evaluate_tool_policy(mutating_tool, mode="coding")
        assert coding_decision.decision == "allow"
        assert resolve_permission_level(mutating_tool, coding_decision) == "ask"


def test_evaluate_tool_policy_denies_secret_paths_in_all_modes() -> None:
    secret_cases = [
        ("read_file", {"path": "%USERPROFILE%\\.ssh\\id_ed25519"}),
        ("read_file", {"path": "$HOME/.aws/credentials"}),
        ("read_file", {"path": "file:///C:/Users/alice/.env.local"}),
        ("run_command", {"command": "type ..\\.env.production"}),
        ("execute", {"mode": "single", "arguments": {"file_path": "~/.kube/config"}}),
    ]
    for mode in ("chat", "readonly", "coding"):
        for tool, args in secret_cases:
            decision = evaluate_tool_policy(
                tool,
                args,
                mode=mode,
                allow_shell=True,
                allow_web=True,
                route="sdk_tool",
            )
            assert decision.decision == "deny", f"{tool} {args} in {mode}"
            assert decision.rule == "deny_secret_path", f"{tool} {args} in {mode} got {decision.rule}"
            assert resolve_permission_level(tool, decision) == "deny"

    # Safe example/template env files remain allowed in readonly and coding modes
    for safe_path in (".env.example", ".env.template", ".env.sample", ".env.dist", ".env.defaults"):
        for mode in ("readonly", "coding"):
            decision = evaluate_tool_policy("read_file", {"path": safe_path}, mode=mode)
            assert decision.decision == "allow", f"{safe_path} should be allowed in {mode}"
            assert decision.rule != "deny_secret_path"


def test_evaluate_tool_policy_denies_workflow_chain_tools_in_chat_mode() -> None:
    for tool in (
        "repo_map",
        "search_project_memory",
        "search_sessions",
        "ast_preview",
        "parse_test_output",
        "rtk_filter",
        "codemode_search",
    ):
        chat_decision = evaluate_tool_policy(tool, {}, mode="chat", route="workflow_chain")
        assert chat_decision.decision == "deny"
        assert chat_decision.rule == "deny_chat_mode"
        assert resolve_permission_level(tool, chat_decision) == "deny"

        ro_decision = evaluate_tool_policy(tool, {}, mode="readonly", route="workflow_chain")
        assert ro_decision.decision == "allow"
        assert resolve_permission_level(tool, ro_decision) == "allow"


@pytest.mark.asyncio
async def test_build_agent_config_enforces_pre_execution_deny_secret_path_policy(tmp_path: Path) -> None:
    from google.antigravity import types
    from google.antigravity.hooks import policy
    from magnitude_subagent.agent_runner import build_agent_config

    req = AgentRunRequest(
        prompt="inspect files",
        model="m1",
        base_url="http://127.0.0.1:10100/inference/v1",
        workspace=str(tmp_path),
        mode="coding",
        allow_shell=True,
    )
    cfg, _ = build_agent_config(req, tmp_path / "sessions")
    policy_names = [getattr(p, "name", "") for p in (cfg.policies or [])]
    assert "deny_secret_path" in policy_names

    decide_hook = policy.enforce(cfg.policies)
    secret_read = await decide_hook.run(
        None,
        types.ToolCall(id="tc-sec-1", name="read_file", args={"path": str(tmp_path / ".env")}),
    )
    assert secret_read.allow is False

    secret_ssh = await decide_hook.run(
        None,
        types.ToolCall(id="tc-sec-2", name="run_command", args={"CommandLine": "cat ~/.ssh/id_rsa"}),
    )
    assert secret_ssh.allow is False

    safe_read = await decide_hook.run(
        None,
        types.ToolCall(id="tc-ok-1", name="read_file", args={"path": str(tmp_path / ".env.example")}),
    )
    assert safe_read.allow is True




