"""Tests for bounded multi-step workflow chains (`workflow_chains.py`) and MCP tools."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest

from magnitude_subagent.agent_runner import SessionStore
from magnitude_subagent.magnitude_client import MagnitudeClient
from magnitude_subagent.main import create_server
from magnitude_subagent.policy_audit import PolicyAuditStore
from magnitude_subagent.project_memory import ProjectMemory
from magnitude_subagent.task_manager import TaskManager
from magnitude_subagent.workflow_chains import (
    MAX_LOOP_ITERATIONS,
    MAX_STEPS_EXECUTED,
    MAX_WORKFLOW_DEPTH,
    VALID_OPERATORS,
    VALID_STEP_TYPES,
    WorkflowChainStore,
    evaluate_condition,
    execute_workflow_chain,
    interpolate_template,
)


def _extract_payload(call_result) -> dict:
    if isinstance(call_result, dict):
        return call_result
    if isinstance(call_result, tuple) and len(call_result) == 2 and isinstance(call_result[1], dict):
        return call_result[1]
    if isinstance(call_result, list) and call_result:
        first = call_result[0]
        text = getattr(first, "text", None)
        if isinstance(text, str):
            return json.loads(text)
    if hasattr(call_result, "structuredContent") and isinstance(call_result.structuredContent, dict):
        return call_result.structuredContent
    if hasattr(call_result, "content") and call_result.content:
        return json.loads(call_result.content[0].text)
    raise AssertionError(f"Unexpected call_tool return format: {call_result!r}")


def test_interpolate_template_is_single_pass_without_recursive_expansion():
    variables = {"a": "{{b}}", "b": "SECRET_VALUE", "name": "world"}
    assert interpolate_template("hello {{name}} {{a}} {{missing}}", variables) == "hello world {{b}} "


def test_evaluate_condition_all_operators():
    vars_map = {"out": "FAIL: 2 errors", "empty": "   ", "flag": "true", "zero": "0"}
    assert evaluate_condition("out", "contains", "FAIL", vars_map) is True
    assert evaluate_condition("out", "not_contains", "PASS", vars_map) is True
    assert evaluate_condition("{{flag}}", "equals", "true", vars_map) is True
    assert evaluate_condition("{{flag}}", "not_equals", "false", vars_map) is True
    assert evaluate_condition("out", "truthy", "", vars_map) is True
    assert evaluate_condition("empty", "falsy", "", vars_map) is True
    assert evaluate_condition("zero", "falsy", "", vars_map) is True
    with pytest.raises(ValueError):
        evaluate_condition("out", "regex", ".*", vars_map)


def test_chain_store_validates_step_ids_targets_and_loop_depth(tmp_path):
    assert MAX_LOOP_ITERATIONS == 100
    assert MAX_WORKFLOW_DEPTH == 5
    assert MAX_STEPS_EXECUTED == 500
    assert VALID_STEP_TYPES == ("prompt", "tool", "condition", "loop", "memory_save")
    assert VALID_OPERATORS == ("contains", "not_contains", "equals", "not_equals", "truthy", "falsy")

    store = WorkflowChainStore(tmp_path / "chains.sqlite3")

    # Reject empty steps and > 50 steps
    with pytest.raises(ValueError):
        store.save("Empty", [])
    with pytest.raises(ValueError):
        store.save("Too many", [{"id": f"s{i}", "type": "prompt", "prompt": "hi"} for i in range(51)])

    # Reject duplicate step IDs
    with pytest.raises(ValueError):
        store.save(
            "Dup IDs",
            [
                {"id": "s1", "type": "prompt", "prompt": "one"},
                {"id": "s1", "type": "prompt", "prompt": "two"},
            ],
        )

    # Reject dangling condition target
    with pytest.raises(ValueError):
        store.save(
            "Bad target",
            [
                {
                    "id": "c1",
                    "type": "condition",
                    "source": "last_output",
                    "operator": "truthy",
                    "then_step_id": "nonexistent",
                }
            ],
        )

    # Reject dangling loop body_step_ids
    with pytest.raises(ValueError):
        store.save(
            "Bad loop body",
            [{"id": "l1", "type": "loop", "body_step_ids": ["missing"], "max_iterations": 2}],
        )

    # Reject cyclic loop body_step_ids (direct and mutual)
    with pytest.raises(ValueError):
        store.save(
            "Self loop",
            [{"id": "l1", "type": "loop", "body_step_ids": ["l1"], "max_iterations": 2}],
        )
    with pytest.raises(ValueError):
        store.save(
            "Mutual loop cycle",
            [
                {"id": "l1", "type": "loop", "body_step_ids": ["l2"], "max_iterations": 2},
                {"id": "l2", "type": "loop", "body_step_ids": ["l1"], "max_iterations": 2},
            ],
        )

    # Reject nested loop depth > MAX_WORKFLOW_DEPTH (depth 6)
    deep_steps = [
        {"id": f"l{i}", "type": "loop", "body_step_ids": [f"l{i + 1}"], "max_iterations": 1}
        for i in range(1, MAX_WORKFLOW_DEPTH + 1)
    ]
    deep_steps.append({"id": f"l{MAX_WORKFLOW_DEPTH + 1}", "type": "loop", "body_step_ids": ["leaf"], "max_iterations": 1})
    deep_steps.append({"id": "leaf", "type": "prompt", "prompt": "hi"})
    with pytest.raises(ValueError):
        store.save("Too deep", deep_steps)

    # Valid CRUD round-trip
    saved = store.save(
        name="Review Chain",
        description="Checks output and saves summary",
        mode="readonly",
        variables={"topic": "auth"},
        steps=[{"id": "s1", "type": "prompt", "prompt": "Review {{topic}}"}],
    )
    assert store.get(saved["id"]) == saved
    assert [c["id"] for c in store.list()] == [saved["id"]]

    updated = store.save(
        name="Review Chain v2",
        description="Updated",
        mode="coding",
        variables={"topic": "db"},
        steps=[{"id": "s1", "type": "prompt", "prompt": "Review {{topic}}"}],
        chain_id=saved["id"],
    )
    assert updated["id"] == saved["id"]
    assert updated["name"] == "Review Chain v2"

    assert store.delete(saved["id"]) is True
    assert store.get(saved["id"]) is None
    assert store.delete(saved["id"]) is False


@pytest.mark.asyncio
async def test_execute_chain_interpolates_variables_branches_loops_and_saves_memory(tmp_path):
    ws = tmp_path / "repo"
    ws.mkdir()
    memory = ProjectMemory(tmp_path / "memory.sqlite3")
    audit = PolicyAuditStore(tmp_path / "audit.sqlite3")

    chain = {
        "id": "chain-1",
        "name": "Full Chain",
        "mode": "readonly",
        "variables": {"target": "billing", "keep_going": "yes"},
        "steps": [
            {"id": "scan", "type": "tool", "tool_name": "repo_map", "arguments": {"query": "{{target}}"}},
            {"id": "analyze", "type": "prompt", "prompt": "Analyze {{target}} using {{step_scan}}"},
            {
                "id": "branch",
                "type": "condition",
                "source": "last_output",
                "operator": "contains",
                "value": "OK",
                "then_step_id": "repeat",
                "else_step_id": "skip_me",
            },
            {"id": "skip_me", "type": "prompt", "prompt": "SHOULD NOT RUN"},
            {
                "id": "repeat",
                "type": "loop",
                "max_iterations": 3,
                "condition": {"source": "keep_going", "operator": "equals", "value": "yes"},
                "body_step_ids": ["tick"],
            },
            {"id": "tick", "type": "prompt", "prompt": "Tick for {{target}}"},
            {
                "id": "persist",
                "type": "memory_save",
                "title": "Summary for {{target}}",
                "content": "Final={{last_output}} Scan={{step_scan}}",
            },
        ],
    }

    prompt_calls: list[tuple[str, str]] = []
    tool_calls: list[tuple[str, dict]] = []

    async def prompt_runner(prompt: str, instruction: str) -> str:
        prompt_calls.append((prompt, instruction))
        if prompt.startswith("Analyze"):
            return "Analysis OK"
        return f"tick-{len(prompt_calls)}"

    async def tool_runner(tool_name: str, args: dict) -> str:
        tool_calls.append((tool_name, args))
        return f"map:{args['query']}"

    res = await execute_workflow_chain(
        chain,
        runtime_variables={"target": "payments"},
        workspace=str(ws),
        prompt_runner=prompt_runner,
        tool_runner=tool_runner,
        project_memory=memory,
        policy_audit=audit,
    )

    assert res["status"] == "ok"
    assert tool_calls == [("repo_map", {"query": "payments"})]
    # 1 analyze + 3 loop ticks; skip_me must not have run
    assert len(prompt_calls) == 4
    assert all("SHOULD NOT RUN" not in p for p, _ in prompt_calls)
    assert prompt_calls[0][0] == "Analyze payments using map:payments"

    saved_memories = memory.search(str(ws), "Summary for payments", 5)
    assert len(saved_memories) == 1
    assert "Final=tick-4" in saved_memories[0]["content"]
    assert "Scan=map:payments" in saved_memories[0]["content"]


@pytest.mark.asyncio
async def test_backward_condition_branch_halts_at_max_steps_budget():
    chain = {
        "id": "chain-loop",
        "name": "Infinite Backward Branch",
        "mode": "readonly",
        "variables": {},
        "steps": [
            {"id": "s1", "type": "prompt", "prompt": "ping"},
            {
                "id": "s2",
                "type": "condition",
                "source": "last_output",
                "operator": "equals",
                "value": "pong",
                "then_step_id": "s1",
            },
        ],
    }

    async def prompt_runner(prompt: str, instruction: str) -> str:
        return "pong"

    async def tool_runner(tool_name: str, args: dict) -> str:
        return ""

    res = await execute_workflow_chain(
        chain,
        prompt_runner=prompt_runner,
        tool_runner=tool_runner,
        max_steps=12,
    )
    assert res["status"] == "failed"
    assert res["error"] == "step_budget_exceeded"
    assert res["steps_executed"] == 12


@pytest.mark.asyncio
async def test_tool_step_stops_honestly_on_policy_denial_or_unapproved_ask_with_zero_calls(tmp_path):
    audit = PolicyAuditStore(tmp_path / "audit.sqlite3")
    tool_runner = AsyncMock(return_value="should not execute")
    prompt_runner = AsyncMock(return_value="ok")

    # 1. Policy denied in readonly mode (write_file)
    denied_chain = {
        "id": "c-deny",
        "name": "Denied Write",
        "mode": "readonly",
        "variables": {},
        "steps": [
            {"id": "w1", "type": "tool", "tool_name": "write_file", "arguments": {"path": "a.py", "content": "x"}},
            {"id": "after", "type": "prompt", "prompt": "after"},
        ],
    }
    res_deny = await execute_workflow_chain(
        denied_chain,
        prompt_runner=prompt_runner,
        tool_runner=tool_runner,
        policy_audit=audit,
    )
    assert res_deny["status"] == "failed"
    assert res_deny["error"] == "policy_denied"
    assert res_deny["failed_step_id"] == "w1"
    tool_runner.assert_not_awaited()
    prompt_runner.assert_not_awaited()

    # 2. Ask-gated in coding mode without approved_tools
    ask_chain = {
        "id": "c-ask",
        "name": "Ask Write",
        "mode": "coding",
        "variables": {},
        "steps": [
            {"id": "w1", "type": "tool", "tool_name": "write_file", "arguments": {"path": "a.py", "content": "x"}},
        ],
    }
    res_ask = await execute_workflow_chain(
        ask_chain,
        prompt_runner=prompt_runner,
        tool_runner=tool_runner,
        policy_audit=audit,
        approved_tools=frozenset(),
    )
    assert res_ask["status"] == "failed"
    assert res_ask["error"] == "approval_required"
    assert res_ask["failed_step_id"] == "w1"
    tool_runner.assert_not_awaited()

    # 3. Allowed once explicitly in approved_tools
    res_ok = await execute_workflow_chain(
        ask_chain,
        prompt_runner=prompt_runner,
        tool_runner=tool_runner,
        policy_audit=audit,
        approved_tools=frozenset({"write_file"}),
    )
    assert res_ok["status"] == "ok"
    tool_runner.assert_awaited_once()


@pytest.mark.asyncio
async def test_mcp_workflow_chain_crud_and_run_tools_registered(tmp_path):
    ws = tmp_path / "proj"
    ws.mkdir()
    (ws / "app.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")

    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    client.resolve_model = AsyncMock(return_value="qwen-local")
    client.complete_text = AsyncMock(return_value="Model says hi")

    server = create_server(
        magnitude_client=client,
        task_manager=TaskManager(max_concurrent=1),
        session_store=SessionStore(tmp_path),
    )

    tools = {t.name: t for t in await server.list_tools()}
    for name in (
        "magnitude_save_workflow_chain",
        "magnitude_list_workflow_chains",
        "magnitude_delete_workflow_chain",
        "magnitude_run_workflow_chain",
    ):
        assert name in tools
        assert not tools[name].meta

    saved = _extract_payload(
        await server.call_tool(
            "magnitude_save_workflow_chain",
            {
                "name": "Smoke Chain",
                "description": "Map + prompt + memory",
                "mode": "readonly",
                "variables": {"subject": "greet"},
                "steps": [
                    {"id": "s1", "type": "tool", "tool_name": "repo_map", "arguments": {"query": "{{subject}}"}},
                    {"id": "s2", "type": "prompt", "prompt": "Summarize {{subject}}: {{step_s1}}"},
                    {"id": "s3", "type": "memory_save", "title": "Chain {{subject}}", "content": "{{last_output}}"},
                ],
            },
        )
    )
    assert saved["status"] == "ok"
    chain_id = saved["chain"]["id"]

    listed = _extract_payload(await server.call_tool("magnitude_list_workflow_chains", {}))
    assert listed["status"] == "ok"
    assert any(c["id"] == chain_id for c in listed["chains"])

    ran = _extract_payload(
        await server.call_tool(
            "magnitude_run_workflow_chain",
            {
                "chain_id": chain_id,
                "variables": {"subject": "greet"},
                "workspace": str(ws),
                "approved_tools": [],
            },
        )
    )
    assert ran["status"] == "ok"
    assert ran["steps_executed"] == 3
    client.complete_text.assert_awaited_once()

    deleted = _extract_payload(
        await server.call_tool("magnitude_delete_workflow_chain", {"chain_id": chain_id})
    )
    assert deleted["status"] == "ok"
    assert deleted["chain_id"] == chain_id


def test_validate_rejects_cross_boundary_condition_jump_inside_loop_body(tmp_path):
    store = WorkflowChainStore(tmp_path / "chains.sqlite3")
    with pytest.raises(ValueError, match="outside the loop"):
        store.save(
            "Cross-boundary loop jump",
            [
                {"id": "outside", "type": "prompt", "prompt": "outside"},
                {
                    "id": "loop1",
                    "type": "loop",
                    "max_iterations": 2,
                    "body_step_ids": ["cond_in_loop", "body_work"],
                },
                {
                    "id": "cond_in_loop",
                    "type": "condition",
                    "source": "last_output",
                    "operator": "truthy",
                    "then_step_id": "outside",
                    "else_step_id": "body_work",
                },
                {"id": "body_work", "type": "prompt", "prompt": "work"},
            ],
        )

    # Jumps staying inside the loop body remain valid.
    saved = store.save(
        "In-body loop jump",
        [
            {
                "id": "loop1",
                "type": "loop",
                "max_iterations": 2,
                "body_step_ids": ["cond_in_loop", "body_work"],
            },
            {
                "id": "cond_in_loop",
                "type": "condition",
                "source": "last_output",
                "operator": "truthy",
                "then_step_id": "body_work",
            },
            {"id": "body_work", "type": "prompt", "prompt": "work"},
        ],
    )
    assert saved["id"].startswith("chain-")


@pytest.mark.asyncio
async def test_execute_chain_blocks_secret_top_level_workspace_and_chat_mode_tools(tmp_path):
    audit = PolicyAuditStore(tmp_path / "audit.sqlite3")
    tool_runner = AsyncMock(return_value="should not run")
    prompt_runner = AsyncMock(return_value="ok")

    # 1. Secret top-level workspace when step omits workspace arg -> deny_secret_path
    secret_ws_chain = {
        "id": "c-secret-ws",
        "name": "Secret WS",
        "mode": "readonly",
        "variables": {},
        "steps": [
            {"id": "m1", "type": "tool", "tool_name": "repo_map", "arguments": {"query": "id"}},
        ],
    }
    res_secret = await execute_workflow_chain(
        secret_ws_chain,
        workspace="C:\\Users\\alice\\.ssh",
        prompt_runner=prompt_runner,
        tool_runner=tool_runner,
        policy_audit=audit,
    )
    assert res_secret["status"] == "failed"
    assert res_secret["error"] == "policy_denied"
    assert res_secret["failed_step_id"] == "m1"
    tool_runner.assert_not_awaited()
    events = audit.list_events(limit=5)
    assert events[0]["rule"] == "deny_secret_path"

    # 2. Chat mode denies workflow_chain tools with deny_chat_mode
    chat_chain = {
        "id": "c-chat-tool",
        "name": "Chat Tool",
        "mode": "chat",
        "variables": {},
        "steps": [
            {"id": "m1", "type": "tool", "tool_name": "search_project_memory", "arguments": {"query": "auth"}},
        ],
    }
    res_chat = await execute_workflow_chain(
        chat_chain,
        workspace=str(tmp_path),
        prompt_runner=prompt_runner,
        tool_runner=tool_runner,
        policy_audit=audit,
    )
    assert res_chat["status"] == "failed"
    assert res_chat["error"] == "policy_denied"
    assert res_chat["failed_step_id"] == "m1"
    tool_runner.assert_not_awaited()
    events_after = audit.list_events(limit=5)
    assert events_after[0]["rule"] == "deny_chat_mode"


@pytest.mark.asyncio
async def test_mcp_run_workflow_chain_coerces_string_exit_code_and_handles_sqlite_error(tmp_path, monkeypatch):
    import sqlite3

    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    server = create_server(
        magnitude_client=client,
        task_manager=TaskManager(max_concurrent=1),
        session_store=SessionStore(tmp_path),
    )

    saved = _extract_payload(
        await server.call_tool(
            "magnitude_save_workflow_chain",
            {
                "name": "Parse Tests",
                "mode": "readonly",
                "variables": {"rc": "0"},
                "steps": [
                    {
                        "id": "parse",
                        "type": "tool",
                        "tool_name": "parse_test_output",
                        "arguments": {
                            "output": "=== 2 passed in 0.12s ===",
                            "runner": "pytest",
                            "exit_code": "{{rc}}",
                        },
                    }
                ],
            },
        )
    )
    assert saved["status"] == "ok"
    chain_id = saved["chain"]["id"]

    # Interpolated "0" must coerce to int 0 -> passed=True (string "0" != 0 would fail!)
    ran_zero = _extract_payload(
        await server.call_tool(
            "magnitude_run_workflow_chain",
            {"chain_id": chain_id, "variables": {"rc": "0"}},
        )
    )
    assert ran_zero["status"] == "ok"
    parsed_zero = json.loads(ran_zero["results"][0]["output"])
    assert parsed_zero["passed"] is True
    assert parsed_zero["passed_count"] == 2
    assert "exit_code=" not in parsed_zero["summary"]

    # Interpolated "1" must coerce to int 1 -> passed=False with exit_code=1
    ran_one = _extract_payload(
        await server.call_tool(
            "magnitude_run_workflow_chain",
            {"chain_id": chain_id, "variables": {"rc": "1"}},
        )
    )
    assert ran_one["status"] == "ok"
    parsed_one = json.loads(ran_one["results"][0]["output"])
    assert parsed_one["passed"] is False
    assert "exit_code=1" in parsed_one["summary"]

    # Simulate sqlite3.Error raised inside execute_workflow_chain
    async def _boom(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr("magnitude_subagent.main.execute_workflow_chain", _boom)
    err = _extract_payload(
        await server.call_tool("magnitude_run_workflow_chain", {"chain_id": chain_id})
    )
    assert err["status"] == "error"
    assert err["error"] == "workflow_chains_unavailable"
    assert "database is locked" in err["detail"]
