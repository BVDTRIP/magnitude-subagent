"""Tests for magnitude_subagent.main (MCPServer tools & stdio safety)."""

from __future__ import annotations

import asyncio
import json
from contextlib import closing
import sqlite3
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from magnitude_subagent.agent_runner import AgentRunRequest, AgentRunResult, SessionStore, build_agent_config
from magnitude_subagent.codemode_client import CodemodeClient
from magnitude_subagent.magnitude_client import MagnitudeClient, MagnitudeError
from magnitude_subagent.main import PERSONAS, create_server
from magnitude_subagent.personas import PersonaStore, resolve_persona_instructions
from magnitude_subagent.task_manager import TaskManager


def _extract_payload(call_result) -> dict:
    """Normalize MCPServer.call_tool return value into a Python dict."""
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


@pytest.mark.asyncio
async def test_create_server_registers_tools_with_zero_stdout(tmp_path, capsys):
    server = create_server(
        magnitude_client=MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1"),
        task_manager=TaskManager(max_concurrent=1),
        session_store=SessionStore(tmp_path),
    )
    tools = await server.list_tools()
    names = {t.name for t in tools}
    assert names == {
        "magnitude_status",
        "magnitude_ast_preview",
        "magnitude_rtk_filter",
        "magnitude_parse_test_output",
        "magnitude_repo_map",
        "magnitude_inspect_project_rules",
        "magnitude_compact_context",
        "magnitude_search_sessions",
        "magnitude_plan_documentation",
        "magnitude_pal_chat",
        "magnitude_deepagents_plan",
        "magnitude_microsandbox_probe",
        "magnitude_mcp_agent_review",
        "magnitude_validate_json_summary",
        "magnitude_load_model",
        "magnitude_list_personas",
        "magnitude_list_policy_audit",
        "magnitude_list_pending_approvals",
        "magnitude_decide_approval",
        "magnitude_stage_change",
        "magnitude_apply_staged_change",
        "magnitude_discard_staged_change",
        "magnitude_list_staged_changes",
        "magnitude_create_checkpoint",
        "magnitude_list_checkpoints",
        "magnitude_rewind_checkpoint",
        "magnitude_export_conversation",
        "magnitude_export_conversations",
        "magnitude_fork_conversation",
        "magnitude_import_conversation",
        "magnitude_save_project_memory",
        "magnitude_search_project_memory",
        "magnitude_delete_project_memory",
        "magnitude_save_persona",
        "magnitude_delete_persona",
        "magnitude_save_workflow_preset",
        "magnitude_list_workflow_presets",
        "magnitude_delete_workflow_preset",
        "magnitude_run_workflow_preset",
        "magnitude_save_workflow_chain",
        "magnitude_list_workflow_chains",
        "magnitude_delete_workflow_chain",
        "magnitude_run_workflow_chain",
        "magnitude_orchestrate_turn",
        "magnitude_search_capabilities",
        "magnitude_search_providers",
        "magnitude_get_capability_details",
        "magnitude_execute_capability",
        "magnitude_invoke_subagent",
        "magnitude_send_message",
        "magnitude_task_status",
        "magnitude_cancel_task",
        "magnitude_open_chat",
        "magnitude_get_child_result",
        "magnitude_ui_integrations",
        "magnitude_ui_list_sessions",
        "magnitude_ui_get_session",
        "magnitude_ui_delete_session",
    }
    assert capsys.readouterr().out == ""

    tools_by_name = {t.name: t for t in tools}
    assert tools_by_name["magnitude_open_chat"].meta["ui"]["resourceUri"] == "ui://magnitude-subagent/chat.html"
    entrypoints = tools_by_name["magnitude_open_chat"].meta["com.google.antigravity/ui"]["entrypoints"]
    assert {e["type"] for e in entrypoints} == {"aux_pane", "global"}
    # Only magnitude_open_chat should declare aux_pane/global entrypoints so Magnitude Chat appears once.
    aux_tools = [
        t.name
        for t in tools
        if t.meta and "com.google.antigravity/ui" in t.meta
    ]
    assert aux_tools == ["magnitude_open_chat"]
    assert tools_by_name["magnitude_ui_list_sessions"].meta["ui"]["visibility"] == ["app"]
    assert tools_by_name["magnitude_ui_get_session"].meta["ui"]["visibility"] == ["app"]

    resources = await server.list_resources()
    ui_res = [r for r in resources if str(r.uri) == "ui://magnitude-subagent/chat.html"]
    assert len(ui_res) == 1
    assert ui_res[0].mime_type == "text/html;profile=mcp-app"


@pytest.mark.asyncio
async def test_magnitude_status_unreachable_returns_structured_error(tmp_path):
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    client.get_status = AsyncMock(
        side_effect=MagnitudeError("magnitude_unreachable", "connection refused")
    )
    server = create_server(
        magnitude_client=client,
        task_manager=TaskManager(max_concurrent=1),
        session_store=SessionStore(tmp_path),
    )
    res = _extract_payload(await server.call_tool("magnitude_status", {}))
    assert res["status"] == "error"
    assert res["error"] == "magnitude_unreachable"


@pytest.mark.asyncio
async def test_magnitude_load_model_blocked_when_task_is_running(tmp_path):
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    client.resolve_model = AsyncMock(return_value="m1")
    client.load_model = AsyncMock(return_value={"status": "loaded", "model_id": "m2"})

    gate = asyncio.Event()

    async def slow_runner(req: AgentRunRequest) -> AgentRunResult:
        await gate.wait()
        return AgentRunResult(conversation_id="c1", model=req.model, text="ok")

    tm = TaskManager(max_concurrent=1)
    server = create_server(
        magnitude_client=client,
        task_manager=tm,
        session_store=SessionStore(tmp_path),
        runner=slow_runner,
    )

    first = _extract_payload(
        await server.call_tool(
            "magnitude_invoke_subagent",
            {"prompt": "hi", "mode": "chat", "wait_seconds": 0},
        )
    )
    assert first["status"] == "running"

    load_res = _extract_payload(
        await server.call_tool("magnitude_load_model", {"model_id": "m2"})
    )
    assert load_res["status"] == "busy"
    client.load_model.assert_not_awaited()

    gate.set()
    await tm.get_status(first["task_id"], wait_seconds=2)


@pytest.mark.asyncio
async def test_send_message_detects_model_mismatch_when_auto_load_false(tmp_path):
    store = SessionStore(tmp_path)
    store.save_metadata(
        "conv-99",
        {
            "model": "model-a",
            "base_url": "http://127.0.0.1:10100/inference/v1",
            "workspace": None,
            "mode": "chat",
            "profile": "lightweight",
            "skills": None,
            "mcp_servers": None,
            "system_instructions": None,
            "allow_shell": False,
            "allow_web": False,
            "max_tool_calls": 30,
            "max_model_calls": 20,
        },
    )
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    client.get_active_models = AsyncMock(return_value=["model-b"])

    server = create_server(
        magnitude_client=client,
        task_manager=TaskManager(max_concurrent=1),
        session_store=store,
    )
    res = _extract_payload(
        await server.call_tool(
            "magnitude_send_message",
            {"conversation_id": "conv-99", "message": "continue", "auto_load": False},
        )
    )
    assert res["status"] == "error"
    assert res["error"] == "model_mismatch"
    assert res["expected_model"] == "model-a"
    assert res["active_model"] == "model-b"
    assert res["active_models"] == ["model-b"]


@pytest.mark.asyncio
async def test_invoke_subagent_validates_request_before_spawning_task(tmp_path):
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    client.resolve_model = AsyncMock(return_value="m1")
    server = create_server(
        magnitude_client=client,
        task_manager=TaskManager(max_concurrent=1),
        session_store=SessionStore(tmp_path),
    )
    res = _extract_payload(
        await server.call_tool(
            "magnitude_invoke_subagent",
            {"prompt": "fix", "workspace": None, "mode": "coding", "wait_seconds": 0},
        )
    )
    assert res["status"] == "error"
    assert res["error"] == "invalid_request"


@pytest.mark.asyncio
async def test_concurrent_invoke_calls_do_not_bypass_concurrency_limit_during_preflight(tmp_path):
    gate = asyncio.Event()
    resolve_calls = 0

    async def slow_resolve(requested, auto_load):
        nonlocal resolve_calls
        resolve_calls += 1
        await asyncio.sleep(0.05)
        return "m1"

    async def slow_runner(req: AgentRunRequest) -> AgentRunResult:
        await gate.wait()
        return AgentRunResult(conversation_id="c1", model=req.model, text="ok")

    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    client.resolve_model = slow_resolve
    tm = TaskManager(max_concurrent=1)
    server = create_server(
        magnitude_client=client,
        task_manager=tm,
        session_store=SessionStore(tmp_path),
        runner=slow_runner,
    )

    r1, r2 = await asyncio.gather(
        server.call_tool("magnitude_invoke_subagent", {"prompt": "a", "mode": "chat", "wait_seconds": 0}),
        server.call_tool("magnitude_invoke_subagent", {"prompt": "b", "mode": "chat", "wait_seconds": 0}),
    )
    statuses = sorted([_extract_payload(r1)["status"], _extract_payload(r2)["status"]])
    assert statuses == ["busy", "running"]
    gate.set()
    await tm.shutdown_all()


@pytest.mark.asyncio
async def test_open_chat_and_ui_session_tools_return_transcript(tmp_path):
    store = SessionStore(tmp_path)
    store.save_metadata("conv-ui-1", {"model": "qwen-9b", "mode": "coding", "workspace": str(tmp_path)})
    store.append_turn(
        "conv-ui-1",
        {"prompt": "hello", "text": "world", "tool_calls": [{"name": "view_file", "args": {}}]},
    )
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    client.get_status = AsyncMock(
        return_value={"status": "ok", "active_models": ["qwen-9b"], "default_model": "qwen-9b"}
    )
    server = create_server(
        magnitude_client=client,
        task_manager=TaskManager(max_concurrent=1),
        session_store=store,
    )

    opened = _extract_payload(await server.call_tool("magnitude_open_chat", {}))
    assert opened["status"] == "ok"
    assert opened["selected_conversation_id"] == "conv-ui-1"
    assert len(opened["sessions"]) == 1
    assert len(opened["transcript"]) == 1

    listed = _extract_payload(await server.call_tool("magnitude_ui_list_sessions", {}))
    assert listed["status"] == "ok"
    assert listed["sessions"][0]["conversation_id"] == "conv-ui-1"

    detail = _extract_payload(
        await server.call_tool("magnitude_ui_get_session", {"conversation_id": "conv-ui-1"})
    )
    assert detail["status"] == "ok"
    assert detail["transcript"][0]["text"] == "world"

    deleted = _extract_payload(
        await server.call_tool("magnitude_ui_delete_session", {"conversation_id": "conv-ui-1"})
    )
    assert deleted["status"] == "deleted"
    assert store.list_sessions() == []


@pytest.mark.asyncio
async def test_send_message_handles_corrupt_session_metadata_gracefully(tmp_path):
    store = SessionStore(tmp_path)
    (tmp_path / "bad-conv.meta.json").write_text('{"mode": "chat"}', encoding="utf-8")
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    server = create_server(
        magnitude_client=client,
        task_manager=TaskManager(max_concurrent=1),
        session_store=store,
    )
    res = _extract_payload(
        await server.call_tool(
            "magnitude_send_message",
            {"conversation_id": "bad-conv", "message": "hello"},
        )
    )
    assert res["status"] == "error"
    assert res["error"] == "corrupt_session"


@pytest.mark.asyncio
async def test_magnitude_status_handles_invalid_harness_env_gracefully(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGNITUDE_HARNESS", "nonexistent-harness")
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    client.get_status = AsyncMock(return_value={"status": "ok", "active_models": ["m1"]})
    server = create_server(
        magnitude_client=client,
        task_manager=TaskManager(max_concurrent=1),
        session_store=SessionStore(tmp_path),
    )
    res = _extract_payload(await server.call_tool("magnitude_status", {}))
    assert res["status"] == "error"
    assert res["error"] == "invalid_harness"


@pytest.mark.asyncio
async def test_send_message_handles_null_numeric_metadata_gracefully(tmp_path):
    store = SessionStore(tmp_path)
    (tmp_path / "null-meta.meta.json").write_text(
        json.dumps({"model": "m1", "max_subagent_depth": None, "max_tool_calls": "bad"}),
        encoding="utf-8",
    )
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    client.get_active_models = AsyncMock(return_value=["m1"])
    server = create_server(
        magnitude_client=client,
        task_manager=TaskManager(max_concurrent=1),
        session_store=store,
    )
    res = _extract_payload(
        await server.call_tool(
            "magnitude_send_message",
            {"conversation_id": "null-meta", "message": "hello"},
        )
    )
    assert res["status"] == "error"
    assert res["error"] == "corrupt_session"



@pytest.mark.asyncio
async def test_invoke_subagent_and_send_message_propagate_subagent_settings(tmp_path):
    captured_requests: list[AgentRunRequest] = []
    store = SessionStore(tmp_path)
    conv_id = "11111111-2222-3333-4444-555555555555"

    async def recording_runner(req: AgentRunRequest) -> AgentRunResult:
        captured_requests.append(req)
        store.save_metadata(
            conv_id,
            {
                "model": req.model,
                "base_url": req.base_url,
                "workspace": req.workspace,
                "mode": req.mode,
                "profile": req.profile,
                "skills": req.skills,
                "mcp_servers": req.mcp_servers,
                "system_instructions": req.system_instructions,
                "allow_shell": req.allow_shell,
                "allow_web": req.allow_web,
                "max_tool_calls": req.max_tool_calls,
                "max_model_calls": req.max_model_calls,
                "enable_subagents": req.enable_subagents,
                "max_subagent_depth": req.max_subagent_depth,
            },
        )
        return AgentRunResult(conversation_id=conv_id, model=req.model, text="ok")

    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    client.resolve_model = AsyncMock(return_value="m1")
    client.get_active_models = AsyncMock(return_value=["m1"])

    server = create_server(
        magnitude_client=client,
        task_manager=TaskManager(max_concurrent=1),
        session_store=store,
        runner=recording_runner,
    )

    res1 = _extract_payload(
        await server.call_tool(
            "magnitude_invoke_subagent",
            {
                "prompt": "delegate task",
                "workspace": str(tmp_path),
                "mode": "coding",
                "enable_subagents": True,
                "max_subagent_depth": 2,
                "wait_seconds": 5,
            },
        )
    )
    assert res1["status"] == "completed"
    assert len(captured_requests) == 1
    assert captured_requests[0].enable_subagents is True
    assert captured_requests[0].max_subagent_depth == 2

    res2 = _extract_payload(
        await server.call_tool(
            "magnitude_send_message",
            {
                "conversation_id": conv_id,
                "message": "follow up",
                "wait_seconds": 5,
            },
        )
    )
    assert res2["status"] == "completed"
    assert len(captured_requests) == 2
    assert captured_requests[1].enable_subagents is True
    assert captured_requests[1].max_subagent_depth == 2


@pytest.mark.asyncio
async def test_magnitude_status_exposes_harness_and_skill_roots(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGNITUDE_HARNESS", "codex")
    monkeypatch.delenv("MAGNITUDE_SKILL_ROOTS", raising=False)

    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    client.get_status = AsyncMock(
        return_value={
            "status": "ok",
            "base_url": "http://127.0.0.1:10100/inference/v1",
            "active_models": ["m1"],
            "default_model": "m1",
            "installed_models": [{"id": "m1", "name": "M1", "status": "Ready"}],
        }
    )
    server = create_server(
        magnitude_client=client,
        task_manager=TaskManager(max_concurrent=1),
        session_store=SessionStore(tmp_path),
    )

    res = _extract_payload(await server.call_tool("magnitude_status", {}))
    assert res["status"] == "ok"
    assert res["base_url"] == "http://127.0.0.1:10100/inference/v1"
    assert res["active_models"] == ["m1"]
    assert res["default_model"] == "m1"
    assert res["installed_models"] == [{"id": "m1", "name": "M1", "status": "Ready"}]
    assert res["harness"] == "codex"
    assert res["skill_roots"] == [
        str(Path.home() / ".codex" / "skills"),
        str(Path.home() / ".agents" / "skills"),
    ]


@pytest.mark.asyncio
async def test_auto_load_requires_exclusive_reservation_when_multi_concurrent(tmp_path):
    gate = asyncio.Event()

    async def slow_runner(req):
        await gate.wait()
        return AgentRunResult(conversation_id="c1", model=req.model, text="done")

    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    client.resolve_model = AsyncMock(return_value="m1")
    tm = TaskManager(max_concurrent=2)
    server = create_server(
        magnitude_client=client,
        task_manager=tm,
        session_store=SessionStore(tmp_path),
        runner=slow_runner,
    )

    first = _extract_payload(
        await server.call_tool(
            "magnitude_invoke_subagent",
            {"prompt": "first", "mode": "chat", "wait_seconds": 0},
        )
    )
    assert first["status"] == "running"

    second = _extract_payload(
        await server.call_tool(
            "magnitude_invoke_subagent",
            {"prompt": "second", "mode": "chat", "auto_load": True, "wait_seconds": 0},
        )
    )
    assert second["status"] == "busy"
    gate.set()
    await tm.shutdown_all()


@pytest.mark.asyncio
async def test_inline_ui_meta_present_without_duplicate_entrypoints():
    from magnitude_subagent.main import APP_URI

    server = create_server()
    tools = {t.name: t for t in await server.list_tools()}
    assert tools["magnitude_invoke_subagent"].meta == {"ui": {"resourceUri": APP_URI}}
    assert tools["magnitude_send_message"].meta == {"ui": {"resourceUri": APP_URI}}
    entrypoint_tools = [
        name
        for name, t in tools.items()
        if isinstance(t.meta, dict) and "com.google.antigravity/ui" in t.meta
    ]
    assert entrypoint_tools == ["magnitude_open_chat"]






@pytest.mark.parametrize("resume", [False, True])
async def test_cancelled_handoff_releases_slot(tmp_path, resume):
    manager = TaskManager(max_concurrent=1)
    attempted = asyncio.Event()
    started = asyncio.Event()

    async def runner(req):
        started.set()
        return AgentRunResult(conversation_id="11111111-2222-3333-4444-555555555555", model=req.model, text="ok")

    start_task = manager.start_task

    async def contended_start(*args, **kwargs):
        async with manager._lock:
            pending = asyncio.create_task(start_task(*args, **kwargs))
            await asyncio.sleep(0)
            attempted.set()
            return await pending

    manager.start_task = contended_start
    store = SessionStore(tmp_path)
    store.save_metadata("11111111-2222-3333-4444-555555555555", {"model": "m1", "mode": "chat"})
    client = MagnitudeClient()
    client.resolve_model = AsyncMock(return_value="m1")
    client.get_active_models = AsyncMock(return_value=["m1"])
    server = create_server(client, manager, store, runner)
    name = "magnitude_send_message" if resume else "magnitude_invoke_subagent"
    args = ({"conversation_id": "11111111-2222-3333-4444-555555555555", "message": "next"} if resume
            else {"prompt": "hello", "mode": "chat"})
    call = asyncio.create_task(server.call_tool(name, args))
    async with asyncio.timeout(2):
        await attempted.wait()
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call
    assert not started.is_set()
    assert manager.has_active_tasks() is None
    manager.start_task = start_task
    assert _extract_payload(await server.call_tool(name, args))["status"] == "completed"


async def test_same_conversation_resume_and_delete_are_busy(tmp_path):
    manager = TaskManager(max_concurrent=2)
    store = SessionStore(tmp_path)
    for conversation_id in ("aaaaaaaa-1111-2222-3333-444444444444", "bbbbbbbb-1111-2222-3333-444444444444"):
        store.save_metadata(conversation_id, {"model": "m1", "mode": "chat"})
    client = MagnitudeClient()
    client.get_active_models = AsyncMock(return_value=["m1"])
    release = asyncio.Event()

    async def runner(req):
        await release.wait()
        return AgentRunResult(conversation_id=req.conversation_id, model=req.model, text="ok")

    server = create_server(client, manager, store, runner)

    async def resume(conversation_id):
        return _extract_payload(await server.call_tool("magnitude_send_message", {
            "conversation_id": conversation_id, "message": "next", "wait_seconds": 0,
        }))

    try:
        first = await resume("aaaaaaaa-1111-2222-3333-444444444444")
        assert first["status"] == "running", first
        assert (await resume("aaaaaaaa-1111-2222-3333-444444444444"))["status"] == "busy"
        deletion = await server.call_tool("magnitude_ui_delete_session", {"conversation_id": "aaaaaaaa-1111-2222-3333-444444444444"})
        assert _extract_payload(deletion)["status"] == "busy"
        assert (await resume("bbbbbbbb-1111-2222-3333-444444444444"))["status"] == "running"
    finally:
        release.set()
        await manager.shutdown_all()
    assert store.load_metadata("aaaaaaaa-1111-2222-3333-444444444444")["model"] == "m1"


@pytest.mark.parametrize("wait_seconds", [0, 2])
async def test_invoke_json_summary_keeps_original_text(tmp_path, monkeypatch, respx_mock, wait_seconds):
    original = ' {"summary":"read-only, } text", }\n'

    def forbidden(*args, **kwargs):
        pytest.fail("structured chat must never enter the SDK or discover attachments")

    for name in ("main.build_agent_config", "main.run_agent_turn", "agent_runner.resolve_skills_paths",
                 "agent_runner.load_allowlisted_mcp_servers"):
        monkeypatch.setattr(f"magnitude_subagent.{name}", forbidden)
    store = SessionStore(tmp_path)
    url = "http://127.0.0.1:10100/inference/v1"
    client = MagnitudeClient(base_url=url, api_key="fixture-key")
    client.resolve_model = AsyncMock(return_value="m1")
    route = respx_mock.post(f"{url}/chat/completions").respond(json={
        "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": original}}],
    })
    server = create_server(magnitude_client=client, session_store=store)
    res = _extract_payload(await server.call_tool("magnitude_invoke_subagent", {
        "mode": "chat", "prompt": "Summarize this", "output_mode": "json_summary", "wait_seconds": wait_seconds,
    }))
    if res["status"] == "running":
        res = _extract_payload(await server.call_tool(
            "magnitude_task_status", {"task_id": res["task_id"], "wait_seconds": 2},
        ))
    assert res["status"] == "completed", res
    assert res["text"] == original
    assert res["structured_output"] == {"summary": "read-only, } text"}
    assert res["json_repaired"] is True
    assert res["tool_calls"] == [] and res["conversation_id"] == ""
    assert not store.list_sessions()
    assert route.call_count == 1
    assert route.calls.last.request.headers["Authorization"] == "Bearer fixture-key"
    request = json.loads(route.calls.last.request.content)
    assert not {"tools", "tool_choice", "functions", "function_call", "response_format"} & request.keys()
    assert request["stream"] is False and request["model"] == "m1"
    assert any('"summary"' in message["content"] for message in request["messages"])


@pytest.mark.parametrize("conflict", [
    {"mode": "readonly"}, {"mode": "coding"}, {"workspace": "."},
    {"skills": ["test"]}, {"mcp_servers": ["test"]}, {"enable_subagents": True},
    {"allow_web": True}, {"allow_shell": True},
])
async def test_invoke_json_summary_rejects_capabilities(tmp_path, conflict):
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    client.resolve_model = AsyncMock(return_value="m1")
    runner = AsyncMock()
    server = create_server(magnitude_client=client, session_store=SessionStore(tmp_path), runner=runner)
    result = _extract_payload(await server.call_tool("magnitude_invoke_subagent", {
        "mode": "chat", "prompt": "Summarize", "output_mode": "json_summary", "auto_load": True, **conflict,
    }))
    assert result["error"] == "invalid_request"
    client.resolve_model.assert_not_awaited()
    runner.assert_not_awaited()


@pytest.mark.parametrize("text", [
    '', 'secret before {"summary":"ok",}', '{"summary":"ok",} secret after',
    '```json\n{"summary":"ok",}\n```', '{"summary":"secret","summary":"ok",}',
    r'{"summ\u0061ry":"secret","summary":"ok"}', '{"summary":NaN,}',
    '{"summary":Infinity}', '{"summary":1e9999}', '{"summary":true}',
    '{"summary":"ok","extra":1,}', '[{"summary":"ok",}]',
    '{"summary":{"a":"secret",},}', '{"summary":"ok",,}', '{"summary":"unfinished}',
    '{"summary":"  "}', r'{"summary":"\ud800"}', '{"summary":"' + 'x' * 1001 + '"}',
    ' ' * 4097 + '{"summary":"ok",}',
])
def test_json_summary_rejects_ambiguous_or_invalid_text(text):
    from magnitude_subagent.structured_output import InvalidStructuredOutput, parse_json_summary

    with pytest.raises(InvalidStructuredOutput, match="invalid_structured_output") as exc:
        parse_json_summary(text)
    assert "secret" not in str(exc.value)


def test_json_summary_keeps_valid_json_and_checks_upstream_agreement(monkeypatch):
    from magnitude_subagent import structured_output

    assert structured_output.parse_json_summary('{"summary":"ok"}') == ({"summary": "ok"}, False)
    repair_calls = []

    def disagree(text, **kwargs):
        repair_calls.append((text, kwargs))
        return {"summary": "different"}

    monkeypatch.setattr(structured_output, "repair_json", disagree)
    with pytest.raises(structured_output.InvalidStructuredOutput):
        structured_output.parse_json_summary('{"summary":"ok",}')
    assert repair_calls and repair_calls[0][1] == {"return_objects": True, "strict": True}


@pytest.mark.parametrize("case", ["invalid_text", "tool_call", "function_call", "length", "duplicate_tool_calls", "duplicate_content", "duplicate_choices", "http_error"])
async def test_json_summary_failure_has_no_raw_progress_or_transcript(tmp_path, respx_mock, case):
    secret = "private raw model fragment"
    message = {"role": "assistant", "content": '{"summary":"valid"}'}
    choice = {"finish_reason": "stop", "message": message}
    if case == "invalid_text":
        message["content"] = secret
    elif case == "tool_call":
        message["tool_calls"] = [{"function": {"arguments": secret}}]
    elif case == "function_call":
        message["function_call"] = {"arguments": secret}
    elif case == "length":
        choice["finish_reason"] = "length"

    store = SessionStore(tmp_path)
    url = "http://127.0.0.1:10100/inference/v1"
    client = MagnitudeClient(base_url=url)
    client.resolve_model = AsyncMock(return_value="m1")
    route = respx_mock.post(f"{url}/chat/completions")
    if case == "http_error":
        route.respond(status_code=500, text=secret)
    elif case.startswith("duplicate_"):
        envelope = json.dumps({"choices": [choice]})
        field, value = {
            "duplicate_tool_calls": ("role", '"tool_calls":[{"function":{"arguments":"secret"}}],"tool_calls":null,'),
            "duplicate_content": ("content", '"content":"secret",'),
            "duplicate_choices": ("choices", '"choices":[],'),
        }[case]
        route.respond(text=envelope.replace(f'"{field}":', f'{value}"{field}":', 1))
    else:
        route.respond(json={"choices": [choice]})
    server = create_server(magnitude_client=client, session_store=store)
    res = _extract_payload(await server.call_tool("magnitude_invoke_subagent", {
        "mode": "chat", "prompt": "Summarize", "output_mode": "json_summary", "wait_seconds": 2,
    }))
    assert res["status"] == "failed"
    assert ("structured_turn_failed" if case == "http_error" else "invalid_structured_output") in res["error"]
    assert secret not in json.dumps(res)
    assert route.call_count == 1
    assert not store.list_sessions()


@pytest.mark.parametrize("case", ["oversized", "timeout", "cancel", "redirect"])
async def test_json_summary_transport_bounds(tmp_path, respx_mock, case):
    import httpx

    started = asyncio.Event()
    closed = asyncio.Event()

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            started.set()
            if case == "oversized":
                for _ in range(9):
                    yield b"x" * 8192
                pytest.fail("must stop consuming once the body exceeds 64 KiB")
            else:
                await asyncio.Event().wait()

        async def aclose(self):
            closed.set()

    url = "http://127.0.0.1:10100/inference/v1"
    client = MagnitudeClient(base_url=url, timeout=0.25 if case == "timeout" else 3.0)
    client.resolve_model = AsyncMock(return_value="m1")
    route = respx_mock.post(f"{url}/chat/completions")
    if case == "redirect":
        route.respond(status_code=307, headers={"Location": "https://other.invalid/chat/completions"})
    else:
        route.mock(side_effect=lambda request: httpx.Response(200, stream=Body()))
    tm = TaskManager()
    server = create_server(magnitude_client=client, session_store=SessionStore(tmp_path), task_manager=tm)
    try:
        result = _extract_payload(await server.call_tool("magnitude_invoke_subagent", {
            "mode": "chat", "prompt": "Summarize", "output_mode": "json_summary", "wait_seconds": 0,
        }))
        if case == "cancel":
            await asyncio.wait_for(started.wait(), timeout=2)
            result = _extract_payload(await server.call_tool("magnitude_cancel_task", {"task_id": result["task_id"]}))
            assert result["status"] == "cancelled"
        else:
            result = await tm.get_status(result["task_id"], wait_seconds=2)
            assert result["status"] == "failed"
            code = "invalid_structured_output" if case == "oversized" else "structured_turn_failed"
            assert code in result["error"]
            if case == "timeout":
                assert "deadline exceeded" in result["error"]
        if case != "redirect":
            assert started.is_set() and closed.is_set()
        assert len(respx_mock.calls) == 1
    finally:
        await tm.shutdown_all()


@pytest.mark.parametrize("authority", ["proxy", "all_proxy", "userinfo", "query", "fragment"])
async def test_json_summary_authority_before_model_preflight(tmp_path, monkeypatch, authority):
    monkeypatch.setattr("magnitude_subagent.magnitude_client.getproxies", lambda: (
        {"http" if authority == "proxy" else "all": "http://proxy.invalid:8080", "no": "*"}
        if authority.endswith("proxy") else {}
    ), raising=False)
    suffix = {"query": "?token=private", "fragment": "#private"}.get(authority, "")
    prefix = "private@" if authority == "userinfo" else ""
    client = MagnitudeClient(base_url=f"http://{prefix}127.0.0.1:10100/inference/v1{suffix}")
    client.resolve_model = AsyncMock(return_value="m1")
    tm = TaskManager()
    tm.try_reserve = AsyncMock(wraps=tm.try_reserve)
    server = create_server(magnitude_client=client, session_store=SessionStore(tmp_path), task_manager=tm)
    try:
        result = _extract_payload(await server.call_tool("magnitude_invoke_subagent", {
            "mode": "chat", "prompt": "Summarize", "output_mode": "json_summary", "auto_load": True,
        }))
        assert result["error"] == ("structured_proxy_blocked" if authority.endswith("proxy") else "invalid_structured_base_url")
        assert "private" not in json.dumps(result)
        client.resolve_model.assert_not_awaited()
        tm.try_reserve.assert_not_awaited()
    finally:
        await tm.shutdown_all()


@pytest.mark.asyncio
async def test_inline_ast_tool_has_no_path_or_execution_authority(tmp_path):
    sentinel = tmp_path / 'fixture.py'
    sentinel.write_text('format_label("not inline")', encoding='utf-8')
    original = sentinel.read_bytes()
    runner = AsyncMock(side_effect=AssertionError('AST preview must not start a model'))
    server = create_server(session_store=SessionStore(tmp_path / 'sessions'), runner=runner)
    tool = next((t for t in await server.list_tools() if t.name == 'magnitude_ast_preview'), None)
    assert tool is not None
    assert set(tool.input_schema['properties']) == {'source', 'pattern', 'replacement'}
    assert set(tool.input_schema['required']) == {'source', 'pattern'}

    async def call(source, pattern, replacement):
        return _extract_payload(await server.call_tool(tool.name, {
            'source': source, 'pattern': pattern, 'replacement': replacement,
        }))

    assert await call(repr(str(sentinel)), 'format_label($X)', 'None') == {
        'status': 'ok', 'matches': [], 'preview': repr(str(sentinel)),
    }
    assert await call('f("\U0001f600"); f("ok")', 'f($X)', 'g("literal $X")') == {
        'status': 'ok', 'matches': [{'start': 0, 'end': 6}, {'start': 8, 'end': 15}],
        'preview': 'g("literal $X"); g("literal $X")',
    }
    assert (await call('x' * 8193, 'x', None))['error'] == 'limit_exceeded'
    assert (await call('x', 'x\ny', None))['error'] == 'invalid_pattern'
    assert (await call('f(f(x))', 'f($X)', 'None'))['error'] == 'overlapping_matches'
    assert sentinel.read_bytes() == original
    runner.assert_not_awaited()

@pytest.mark.asyncio
async def test_inline_guidance_tool_never_starts_model(tmp_path):
    runner = AsyncMock(side_effect=AssertionError("validation must not start a model"))
    server = create_server(session_store=SessionStore(tmp_path), runner=runner)
    tool = next(t for t in await server.list_tools() if t.name == "magnitude_validate_json_summary")
    assert set(tool.input_schema["properties"]) == {"candidate"}
    assert tool.input_schema["required"] == ["candidate"]
    result = await server.call_tool(tool.name, {"candidate": '{"summary":"ready"}'})
    assert _extract_payload(result) == {"status": "ok", "valid": True}
    runner.assert_not_awaited()


async def test_planner_missing_extra_precedes_model_discovery(tmp_path, monkeypatch):
    from magnitude_subagent import typed_planner
    monkeypatch.setattr(typed_planner, "find_spec", lambda name: None)
    monkeypatch.setattr("magnitude_subagent.magnitude_client.getproxies", lambda: {})
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    client.resolve_model = AsyncMock(side_effect=AssertionError("must not discover model"))
    manager = TaskManager()
    manager.try_reserve = AsyncMock(wraps=manager.try_reserve)
    server = create_server(magnitude_client=client, task_manager=manager, session_store=SessionStore(tmp_path))
    response = _extract_payload(await server.call_tool("magnitude_plan_documentation", {"brief": "Improve README"}))
    assert response["error"] == "planner_unavailable"
    client.resolve_model.assert_not_awaited()
    manager.try_reserve.assert_not_awaited()


@pytest.mark.asyncio
async def test_child_result_is_addressable_only_within_its_parent(tmp_path):
    store = SessionStore(tmp_path)
    child = {"trajectory_id": "child", "parent_trajectory_id": "parent",
             "text": "child answer", "status": "completed"}
    store.append_turn("parent", {"child_results": [child]})
    server = create_server(session_store=store)
    payload = _extract_payload(await server.call_tool("magnitude_get_child_result", {
        "conversation_id": "parent", "trajectory_id": "child",
    }))
    assert payload["child"] == child
    unknown = _extract_payload(await server.call_tool("magnitude_get_child_result", {
        "conversation_id": "other", "trajectory_id": "child",
    }))
    assert unknown["error"] == "unknown_child_trajectory"


async def test_local_qwen_summary_bounds_generation_without_enabling_tools(tmp_path, respx_mock):
    url = "http://127.0.0.1:10100/inference/v1"
    model = "hf:unsloth/Qwen3.5-4B-MTP-GGUF/Qwen3.5-4B-UD-Q4_K_XL.gguf"
    client = MagnitudeClient(base_url=url)
    client.resolve_model = AsyncMock(return_value=model)
    route = respx_mock.post(f"{url}/chat/completions").respond(json={
        "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": '{"summary":"fixture",}'}}],
    })
    server = create_server(magnitude_client=client, session_store=SessionStore(tmp_path))
    result = _extract_payload(await server.call_tool("magnitude_invoke_subagent", {
        "mode": "chat", "model": model, "prompt": "Summarize", "output_mode": "json_summary", "auto_load": False,
    }))
    assert result["json_repaired"] is True
    payload = json.loads(route.calls.last.request.content)
    assert payload["reasoning_effort"] == "none"
    assert payload["max_tokens"] == 768
    assert "tools" not in payload


@pytest.mark.parametrize("candidate,expected", [
    ('{"summary":"fixture"}', "completed"),
    ('{"summary":"fixture",}', "failed"),
    ('{"summary":"fixture","extra":true}', "failed"),
])
async def test_constrained_summary_sends_schema_and_rejects_nonconforming_output(
    tmp_path, respx_mock, candidate, expected,
):
    url = "http://127.0.0.1:10100/inference/v1"
    model = "hf:unsloth/Qwen3.5-4B-MTP-GGUF/Qwen3.5-4B-UD-Q4_K_XL.gguf"
    client = MagnitudeClient(base_url=url)
    client.resolve_model = AsyncMock(return_value=model)
    route = respx_mock.post(f"{url}/chat/completions").respond(json={
        "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": candidate}}],
    })
    server = create_server(magnitude_client=client, session_store=SessionStore(tmp_path))
    result = _extract_payload(await server.call_tool("magnitude_invoke_subagent", {
        "mode": "chat", "model": model, "prompt": "Summarize", "output_mode": "json_summary",
        "constrain_summary": True, "auto_load": False,
    }))
    assert result["status"] == expected
    request = json.loads(route.calls.last.request.content)
    descriptor = request["response_format"]["json_schema"]
    assert request["response_format"]["type"] == "json_schema"
    assert descriptor["strict"] is True
    assert descriptor["schema"]["required"] == ["summary"]
    assert "tools" not in request
    if expected == "completed":
        assert result["structured_output"] == {"summary": "fixture"}
        assert result["json_repaired"] is False

@pytest.mark.asyncio
async def test_persona_applies_to_run_without_granting_tools(tmp_path):
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    client.resolve_model = AsyncMock(return_value="m1")
    runner = AsyncMock(return_value=AgentRunResult(conversation_id="c1", model="m1", text="ok"))
    server = create_server(magnitude_client=client, session_store=SessionStore(tmp_path), runner=runner)

    client.get_status = AsyncMock(return_value={"status": "ok"})
    listing = _extract_payload(await server.call_tool("magnitude_list_personas", {}))
    chat = _extract_payload(await server.call_tool("magnitude_ui_list_sessions", {}))
    assert chat["personas"] == listing["personas"]
    persona = next(p for p in listing["personas"] if p["id"] == "explainer")
    result = _extract_payload(await server.call_tool("magnitude_invoke_subagent", {
        "prompt": "Explain rainfall.", "mode": "chat", "persona_id": "explainer",
        "system_instructions": "Use metric units.",
    }))
    assert result["status"] == "completed"
    req = runner.await_args.args[0]
    assert req.system_instructions == persona["instructions"] + "\n\nUse metric units."
    assert req.mode == "chat"
    assert not req.allow_shell and not req.allow_web and not req.enable_subagents

    unknown = _extract_payload(await server.call_tool("magnitude_invoke_subagent", {
        "prompt": "Explain rainfall.", "mode": "chat", "persona_id": "missing",
    }))
    assert unknown["error"] == "unknown_persona"
    assert client.resolve_model.await_count == 1
    assert runner.await_count == 1

@pytest.mark.asyncio
async def test_custom_persona_lifecycle_across_server_instances(tmp_path):
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    client.resolve_model = AsyncMock(return_value="custom-model")
    client.get_status = AsyncMock(return_value={"status": "ok"})
    runner = AsyncMock(return_value=AgentRunResult(conversation_id="c1", model="custom-model", text="ok"))
    first = create_server(magnitude_client=client, session_store=SessionStore(tmp_path))
    saved = _extract_payload(await first.call_tool("magnitude_save_persona", {
        "name": " Tutor ", "instructions": "Ask a question before giving an answer.", "model": "custom-model",
    }))
    persona_id = saved["persona"]["id"]

    server = create_server(magnitude_client=client, session_store=SessionStore(tmp_path), runner=runner)
    catalog = _extract_payload(await server.call_tool("magnitude_ui_list_sessions", {}))
    assert saved["persona"] in catalog["personas"]
    updated = _extract_payload(await server.call_tool("magnitude_save_persona", {
        "persona_id": persona_id, "name": "Tutor", "instructions": "Use a concrete example.",
        "model": "custom-model",
    }))
    assert updated["persona"]["id"] == persona_id
    request = {"prompt": "Explain rainfall.", "mode": "chat", "persona_id": persona_id}
    result = _extract_payload(await server.call_tool("magnitude_invoke_subagent", request))
    assert result["status"] == "completed"
    client.resolve_model.assert_awaited_with("custom-model", auto_load=False)
    assert runner.await_args.args[0].system_instructions == "Use a concrete example."

    await server.call_tool("magnitude_invoke_subagent", {**request, "model": "explicit-model"})
    client.resolve_model.assert_awaited_with("explicit-model", auto_load=False)

    for target, expected in ((persona_id, "ok"), ("explainer", "error")):
        deleted = _extract_payload(await server.call_tool("magnitude_delete_persona", {"persona_id": target}))
        assert deleted["status"] == expected
    assert _extract_payload(await server.call_tool("magnitude_invoke_subagent", request))["error"] == "unknown_persona"


def test_resolve_persona_instructions_live_fallback_and_none(tmp_path):
    persona_store = PersonaStore(tmp_path / "personas.sqlite3")

    builtin_instructions, builtin_source = resolve_persona_instructions(
        persona_store, "explainer", "Ignored snapshot."
    )
    assert builtin_instructions == PERSONAS["explainer"][1]
    assert builtin_source == "live"

    saved = persona_store.save("Tutor", "Initial live prompt.", None, None)
    assert resolve_persona_instructions(persona_store, saved["id"], "Snapshot.") == (
        "Initial live prompt.",
        "live",
    )

    persona_store.save("Tutor", "Edited live prompt.", None, saved["id"])
    assert resolve_persona_instructions(persona_store, saved["id"], "Snapshot.") == (
        "Edited live prompt.",
        "live",
    )

    assert persona_store.delete(saved["id"]) is True
    assert resolve_persona_instructions(persona_store, saved["id"], "Snapshot.") == (
        "Snapshot.",
        "fallback",
    )
    assert resolve_persona_instructions(persona_store, saved["id"], None) == (None, "none")
    assert resolve_persona_instructions(persona_store, None, None) == (None, "none")
    assert resolve_persona_instructions(persona_store, None, "Snapshot only.") == (
        "Snapshot only.",
        "fallback",
    )


@pytest.mark.asyncio
async def test_send_message_resolves_live_persona_and_falls_back_when_deleted(tmp_path):
    cid = "22222222-2222-3333-4444-555555555555"
    store = SessionStore(tmp_path)
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    client.resolve_model = AsyncMock(return_value="m1")
    client.get_active_models = AsyncMock(return_value=["m1"])
    runner = AsyncMock(return_value=AgentRunResult(conversation_id=cid, model="m1", text="ok"))
    server = create_server(magnitude_client=client, session_store=store, runner=runner)

    saved = _extract_payload(await server.call_tool("magnitude_save_persona", {
        "name": "Tutor",
        "instructions": "Initial live prompt.",
        "model": "m1",
    }))
    persona_id = saved["persona"]["id"]
    store.save_metadata(cid, {
        "model": "m1",
        "mode": "chat",
        "persona_id": persona_id,
        "system_instructions": "Snapshot prompt.",
    })

    await server.call_tool("magnitude_save_persona", {
        "persona_id": persona_id,
        "name": "Tutor",
        "instructions": "Edited live prompt.",
        "model": "m1",
    })
    resumed_live = _extract_payload(await server.call_tool("magnitude_send_message", {
        "conversation_id": cid,
        "message": "Continue.",
    }))
    assert resumed_live["status"] == "completed", resumed_live
    live_req = runner.await_args.args[0]
    assert live_req.system_instructions == "Edited live prompt."
    assert live_req.persona_id == persona_id

    deleted = _extract_payload(await server.call_tool("magnitude_delete_persona", {
        "persona_id": persona_id,
    }))
    assert deleted["status"] == "ok"

    resumed_fallback = _extract_payload(await server.call_tool("magnitude_send_message", {
        "conversation_id": cid,
        "message": "Continue after delete.",
    }))
    assert resumed_fallback["status"] == "completed", resumed_fallback
    fallback_req = runner.await_args.args[0]
    assert fallback_req.system_instructions == "Snapshot prompt."
    assert fallback_req.persona_id == persona_id


@pytest.mark.asyncio
async def test_send_message_preserves_turn1_system_instructions_with_persona(tmp_path):
    cid = "33333333-2222-3333-4444-555555555555"
    store = SessionStore(tmp_path)
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    client.resolve_model = AsyncMock(return_value="m1")
    client.get_active_models = AsyncMock(return_value=["m1"])
    captured: list[AgentRunRequest] = []

    async def recording_runner(req: AgentRunRequest) -> AgentRunResult:
        captured.append(req)
        store.save_metadata(cid, {
            "model": req.model,
            "mode": req.mode,
            "persona_id": req.persona_id,
            "system_instructions": req.system_instructions,
            "custom_system_instructions": req.custom_system_instructions,
        })
        return AgentRunResult(conversation_id=cid, model=req.model, text="ok")

    server = create_server(magnitude_client=client, session_store=store, runner=recording_runner)
    saved = _extract_payload(await server.call_tool("magnitude_save_persona", {
        "name": "Tutor",
        "instructions": "Initial persona prompt.",
        "model": "m1",
    }))
    persona_id = saved["persona"]["id"]

    turn1 = _extract_payload(await server.call_tool("magnitude_invoke_subagent", {
        "prompt": "Explain gravity.",
        "mode": "chat",
        "persona_id": persona_id,
        "system_instructions": "Use metric units.",
    }))
    assert turn1["status"] == "completed"
    assert captured[0].system_instructions == "Initial persona prompt.\n\nUse metric units."
    assert captured[0].custom_system_instructions == "Use metric units."

    await server.call_tool("magnitude_save_persona", {
        "persona_id": persona_id,
        "name": "Tutor",
        "instructions": "Updated persona prompt.",
        "model": "m1",
    })

    turn2 = _extract_payload(await server.call_tool("magnitude_send_message", {
        "conversation_id": cid,
        "message": "Now explain inertia.",
    }))
    assert turn2["status"] == "completed"
    assert captured[1].system_instructions == "Updated persona prompt.\n\nUse metric units."
    assert captured[1].custom_system_instructions == "Use metric units."

    await server.call_tool("magnitude_delete_persona", {"persona_id": persona_id})
    turn3 = _extract_payload(await server.call_tool("magnitude_send_message", {
        "conversation_id": cid,
        "message": "One more example.",
    }))
    assert turn3["status"] == "completed"
    assert captured[2].system_instructions == "Updated persona prompt.\n\nUse metric units."

@pytest.mark.asyncio
async def test_project_memory_persists_and_scopes_all_operations(tmp_path):
    project, other = tmp_path / "project", tmp_path / "other"
    for workspace in (project, other):
        workspace.mkdir()
    storage = tmp_path / "sessions"
    server = create_server(session_store=SessionStore(storage))
    args = {"workspace": str(project), "title": "Caffè", "content": "Use the local fixture.", "source": "project decision"}
    saved = _extract_payload(await server.call_tool("magnitude_save_project_memory", args))
    memory_id = saved["memory_id"]
    restarted = create_server(session_store=SessionStore(storage))

    async def call(tool, **params):
        return _extract_payload(await restarted.call_tool(f"magnitude_{tool}_project_memory", params))

    found = await call("search", workspace=str(project), query="CAFFÈ")
    assert [row["id"] for row in found["memories"]] == [memory_id]
    assert found["memories"][0]["source"] == "project decision"
    assert (await call("search", workspace=str(other)))["memories"] == []
    assert (await call("search", workspace=str(project), query="%"))["memories"] == []
    assert (await call("search", workspace="relative"))["error"] == "invalid_memory"
    assert (await call("search", workspace=str(project), limit=21))["error"] == "invalid_memory"

    assert (await call("save", **{**args, "workspace": str(other)}, memory_id=memory_id))["error"] == "unknown_memory"
    assert (await call("delete", workspace=str(other), memory_id=memory_id))["error"] == "unknown_memory"
    edited = await call("save", **{**args, "content": "Use the updated fixture."}, memory_id=memory_id)
    assert edited["memory_id"] == memory_id
    assert (await call("search", workspace=str(project), query="updated"))["memories"][0]["id"] == memory_id
    assert (await call("delete", workspace=str(project), memory_id=memory_id))["status"] == "ok"
    assert (await call("search", workspace=str(project)))["memories"] == []

@pytest.mark.asyncio
async def test_project_memory_context_is_scoped_bounded_and_opt_in(tmp_path):
    cid = "11111111-2222-3333-4444-555555555555"
    project, other = tmp_path / "project", tmp_path / "other"
    project.mkdir()
    other.mkdir()
    store = SessionStore(tmp_path / "sessions")
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    client.resolve_model = AsyncMock(return_value="m1")
    client.get_active_models = AsyncMock(return_value=["m1"])
    runner = AsyncMock(return_value=AgentRunResult(conversation_id=cid, model="m1", text="ok"))
    server = create_server(magnitude_client=client, session_store=store, runner=runner)

    for workspace, content in ((project, "A" * 1500), (other, "DO_NOT_INCLUDE")):
        await server.call_tool("magnitude_save_project_memory", {
            "workspace": str(workspace), "title": "Calibration", "content": content, "source": "fixture",
        })

    args = {"prompt": "Find the calibration.", "mode": "readonly", "workspace": str(project)}
    await server.call_tool("magnitude_invoke_subagent", {**args, "project_memory_query": "calibration"})
    req = runner.await_args.args[0]
    assert req.prompt == args["prompt"] and req.system_instructions is None
    record, = json.loads(req.project_memory_context)
    assert record["content"] == "A" * 1200
    assert record["truncated"] and record["source"] == "fixture"
    await server.call_tool("magnitude_invoke_subagent", args)
    assert runner.await_args.args[0].project_memory_context is None

    store.save_metadata(cid, {"model": "m1", "mode": "readonly", "workspace": str(project)})
    resumed = _extract_payload(await server.call_tool("magnitude_send_message", {
        "conversation_id": cid, "message": "Retry.", "project_memory_query": "calibration",
    }))
    assert resumed["status"] == "completed", resumed
    assert json.loads(runner.await_args.args[0].project_memory_context) == [record]

    store.save_metadata(cid, {
        "model": "m1", "mode": "readonly", "workspace": str(project), "base_url": "https://example.com/v1",
    })
    rejected = _extract_payload(await server.call_tool("magnitude_send_message", {
        "conversation_id": cid, "message": "Retry.", "project_memory_query": "calibration",
    }))
    assert rejected["error"] == "invalid_memory"
    assert runner.await_count == 3

@pytest.mark.asyncio
async def test_project_memory_ranked_search_prioritizes_coverage_and_title(tmp_path):
    project, other = tmp_path / "project", tmp_path / "other"
    project.mkdir()
    other.mkdir()
    server = create_server(session_store=SessionStore(tmp_path / "state"))
    for workspace, title, content in (
        (project, "Caffè", "Calibration completed."),
        (project, "Notes", "Calibration completed for caffè."),
        (project, "Caffè only", "No second match."),
        (other, "Calibration caffè", "Private other project entry."),
    ):
        result = await server.call_tool("magnitude_save_project_memory", {
            "workspace": str(workspace), "title": title, "content": content, "source": "fixture",
        })
        assert _extract_payload(result)["status"] == "ok"

    params = {"workspace": str(project), "query": "CAFFÈ calibration caffè"}
    literal = await server.call_tool("magnitude_search_project_memory", params)
    assert _extract_payload(literal)["memories"] == []
    ranked = await server.call_tool("magnitude_search_project_memory", {**params, "search_mode": "ranked"})
    assert [row["title"] for row in _extract_payload(ranked)["memories"]] == ["Caffè", "Notes", "Caffè only"]

@pytest.mark.asyncio
async def test_export_conversation_contains_messages_without_runtime_metadata(tmp_path):
    store = SessionStore(tmp_path)
    store.save_metadata("conv-export", {"model": "m1", "system_instructions": "private instructions"})
    store.append_turn("conv-export", {
        "prompt": "Caffè?", "text": "Sì.", "tool_calls": [{"arguments": {"secret": "private tool data"}}],
    })
    server = create_server(session_store=store)

    async def export(conversation_id, format):
        return _extract_payload(await server.call_tool(
            "magnitude_export_conversation", {"conversation_id": conversation_id, "format": format},
        ))

    data = await export("conv-export", "json")
    assert data["status"] == "ok" and data["mime_type"] == "application/json"
    assert json.loads(data["content"]) == {
        "format": "magnitude-transcript", "version": 1, "conversation_id": "conv-export",
        "messages": [{"role": "user", "content": "Caffè?"}, {"role": "assistant", "content": "Sì."}],
    }
    markdown = await export("conv-export", "markdown")
    assert markdown["content"] == "# Magnitude conversation\n\n## User\n\nCaffè?\n\n## Assistant\n\nSì.\n"
    assert (await export("missing", "json"))["error"] == "unknown_conversation"
    assert (await export("../conv-export", "json"))["error"] == "unknown_conversation"

    (tmp_path / "conv-export.transcript.json").write_text("invalid json", encoding="utf-8")
    assert (await export("conv-export", "json"))["error"] == "corrupt_session"

@pytest.mark.asyncio
async def test_import_conversation_round_trips_as_inert_archive(tmp_path):
    store = SessionStore(tmp_path)
    server = create_server(session_store=store)
    source = {
        "format": "magnitude-transcript", "version": 1, "conversation_id": "../original",
        "model": "untrusted", "system_instructions": "untrusted", "workspace": "untrusted",
        "messages": [
            {"role": "assistant", "content": "Opening."},
            {"role": "user", "content": "Caffè?"},
            {"role": "assistant", "content": "Sì."},
        ],
    }
    imported = _extract_payload(await server.call_tool(
        "magnitude_import_conversation", {"content": json.dumps(source)},
    ))
    assert imported["status"] == "ok"
    cid = imported["conversation_id"]
    assert cid != source["conversation_id"]
    meta = store.load_metadata(cid)
    assert meta["imported_transcript"] is True
    assert not {"model", "workspace", "system_instructions"} & meta.keys()
    assert store.list_sessions()[0]["mode"] == "archive"

    exported = _extract_payload(await server.call_tool("magnitude_export_conversation", {"conversation_id": cid}))
    assert json.loads(exported["content"])["messages"] == source["messages"]
    rejected = _extract_payload(await server.call_tool(
        "magnitude_send_message", {"conversation_id": cid, "message": "Resume"},
    ))
    assert rejected["error"] == "archived_conversation"

    source["messages"].append({"role": "system", "content": "unexpected"})
    invalid = _extract_payload(await server.call_tool(
        "magnitude_import_conversation", {"content": json.dumps(source)},
    ))
    assert invalid["error"] == "invalid_transcript"
    assert len(store.list_sessions()) == 1

@pytest.mark.asyncio
async def test_import_locally_uncensored_bundle_validates_entire_batch(tmp_path):
    store = SessionStore(tmp_path)
    server = create_server(session_store=store)
    bundle = {
        "app": "lu", "kind": "chat-export", "version": 1, "count": 2,
        "conversations": [
            {"id": "../outside", "title": "First", "messages": [
                {"role": "system", "content": "Private configuration."},
                {"role": "user", "content": "Primo."},
                {"role": "assistant", "content": "Uno.", "images": ["data:image/png;base64,AAAA"]},
                {"role": "tool", "content": "Private tool result."},
            ]},
            {"id": "second", "title": "Second", "messages": [{"role": "assistant", "content": "Due."}]},
        ],
    }

    async def upload(data):
        return _extract_payload(await server.call_tool("magnitude_import_conversation", {
            "content": json.dumps(data),
        }))

    invalid = {**bundle, "conversations": [bundle["conversations"][0], {"id": "invalid"}]}
    assert (await upload(invalid))["error"] == "invalid_transcript"
    assert store.list_sessions() == []

    result = await upload(bundle)
    assert result["status"] == "ok" and result["turn_count"] == 2
    first, second = result["conversation_ids"]
    assert store.load_metadata(first)["title"] == "First"
    assert store.load_transcript(first) == [{"prompt": "Primo.", "text": "Uno."}]
    assert store.load_transcript(second) == [{"text": "Due."}]
    assert (await upload(bundle["conversations"][0]))["status"] == "ok"

@pytest.mark.asyncio
async def test_bulk_export_round_trips_selected_conversation_order(tmp_path):
    store = SessionStore(tmp_path)
    for cid, title, prompt in (("one", "First", "Primo?"), ("two", "Second", "Secondo?")):
        store.save_metadata(cid, {"title": title, "system_instructions": "private instructions"})
        store.append_turn(cid, {"prompt": prompt, "text": "Sì."})
    server = create_server(session_store=store)

    async def export(ids):
        return _extract_payload(await server.call_tool(
            "magnitude_export_conversations", {"conversation_ids": ids},
        ))

    assert (await export(["one", "one"]))["error"] == "invalid_export"
    missing = await export(["two", "missing"])
    assert missing["error"] == "unknown_conversation" and "content" not in missing

    bundle = await export(["two", "one"])
    assert bundle["status"] == "ok" and bundle["filename"] == "magnitude-conversations.json"
    assert "private instructions" not in bundle["content"]
    imported = _extract_payload(await server.call_tool(
        "magnitude_import_conversation", {"content": bundle["content"]},
    ))
    assert imported["status"] == "ok"
    ids = imported["conversation_ids"]
    assert ids != ["two", "one"]
    assert [store.load_metadata(cid)["title"] for cid in ids] == ["Second", "First"]
    assert [store.load_transcript(cid)[0]["prompt"] for cid in ids] == ["Secondo?", "Primo?"]


@pytest.mark.asyncio
async def test_persona_sampling_hints_round_trip_store_and_mcp(tmp_path):
    persona_store = PersonaStore(tmp_path / "personas.sqlite3")
    saved = persona_store.save(
        "Precise", "Be concise.", "m1", None, temperature=0.0, top_p=1.0
    )
    assert saved["temperature"] == 0.0
    assert saved["top_p"] == 1.0
    assert persona_store.get(saved["id"]) == saved
    assert persona_store.list() == [saved]

    updated = persona_store.save(
        "Creative", "Be vivid.", "m2", saved["id"], temperature=2.0, top_p=0.85
    )
    assert updated["temperature"] == 2.0
    assert updated["top_p"] == 0.85
    assert persona_store.get(saved["id"]) == updated

    defaulted = persona_store.save("Default", "Plain.", None, None)
    assert defaulted["temperature"] is None
    assert defaulted["top_p"] is None

    server = create_server(session_store=SessionStore(tmp_path / "mcp-sessions"))
    mcp_saved = _extract_payload(await server.call_tool("magnitude_save_persona", {
        "name": "Analyst",
        "instructions": "Cite evidence.",
        "temperature": 0.35,
        "top_p": 0.9,
    }))
    assert mcp_saved["status"] == "ok"
    assert mcp_saved["persona"]["temperature"] == 0.35
    assert mcp_saved["persona"]["top_p"] == 0.9

    listed = _extract_payload(await server.call_tool("magnitude_list_personas", {}))
    assert mcp_saved["persona"] in listed["personas"]


@pytest.mark.asyncio
async def test_persona_sampling_hints_reject_out_of_range_values(tmp_path):
    persona_store = PersonaStore(tmp_path / "personas.sqlite3")
    for kwargs in (
        {"temperature": -0.1},
        {"temperature": 2.01},
        {"temperature": float("nan")},
        {"temperature": True},
        {"top_p": 0.0},
        {"top_p": -0.2},
        {"top_p": 1.01},
        {"top_p": float("inf")},
        {"top_p": False},
    ):
        with pytest.raises(ValueError):
            persona_store.save("Bad", "Prompt.", None, None, **kwargs)

    server = create_server(session_store=SessionStore(tmp_path / "mcp-sessions"))
    bad_temp = _extract_payload(await server.call_tool("magnitude_save_persona", {
        "name": "BadTemp", "instructions": "Prompt.", "temperature": 2.5,
    }))
    assert bad_temp["error"] == "invalid_persona"

    bad_top_p = _extract_payload(await server.call_tool("magnitude_save_persona", {
        "name": "BadTopP", "instructions": "Prompt.", "top_p": 0.0,
    }))
    assert bad_top_p["error"] == "invalid_persona"


def test_persona_store_auto_migrates_legacy_sqlite_schema(tmp_path):
    db_path = tmp_path / "personas.sqlite3"
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("""
            CREATE TABLE personas (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                instructions TEXT NOT NULL,
                model TEXT
            )
        """)
        db.execute(
            "INSERT INTO personas (id, name, instructions, model) VALUES (?, ?, ?, ?)",
            ("legacy-1", "Legacy", "Keep me intact.", "legacy-model"),
        )
        db.commit()

    store = PersonaStore(db_path)
    legacy = store.get("legacy-1")
    assert legacy == {
        "id": "legacy-1",
        "name": "Legacy",
        "instructions": "Keep me intact.",
        "model": "legacy-model",
        "temperature": None,
        "top_p": None,
    }
    assert store.list() == [legacy]

    new_persona = store.save("Modern", "New prompt.", None, None, temperature=0.6, top_p=0.95)
    assert new_persona["temperature"] == 0.6
    assert new_persona["top_p"] == 0.95
    assert [row["id"] for row in store.list()] == ["legacy-1", new_persona["id"]]


@pytest.mark.asyncio
async def test_complete_text_forwards_sampling_hints_and_preserves_qwen_default(respx_mock, monkeypatch):
    monkeypatch.setattr("magnitude_subagent.magnitude_client.getproxies", lambda: {})
    url = "http://127.0.0.1:10100/inference/v1"
    qwen = "hf:unsloth/Qwen3.5-4B-MTP-GGUF/Qwen3.5-4B-UD-Q4_K_XL.gguf"
    route = respx_mock.post(f"{url}/chat/completions").respond(json={
        "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}],
    })
    client = MagnitudeClient(base_url=url)

    # 1. Pinned Qwen GGUF defaults to temperature=0 when temperature is None, omitting top_p.
    assert await client.complete_text(qwen, "Hi", "Be brief.") == "ok"
    payload1 = json.loads(route.calls.last.request.content)
    assert payload1["temperature"] == 0
    assert "top_p" not in payload1

    # 2. Explicit temperature and top_p override defaults on Qwen GGUF.
    assert await client.complete_text(
        qwen, "Hi", "Be brief.", temperature=0.45, top_p=0.9,
    ) == "ok"
    payload2 = json.loads(route.calls.last.request.content)
    assert payload2["temperature"] == 0.45
    assert payload2["top_p"] == 0.9

    # 3. Other models omit sampling hints unless explicitly provided.
    assert await client.complete_text("other-model", "Hi", "Be brief.") == "ok"
    payload3 = json.loads(route.calls.last.request.content)
    assert "temperature" not in payload3
    assert "top_p" not in payload3

    assert await client.complete_text(
        "other-model", "Hi", "Be brief.", temperature=0.7, top_p=0.85,
    ) == "ok"
    payload4 = json.loads(route.calls.last.request.content)
    assert payload4["temperature"] == 0.7
    assert payload4["top_p"] == 0.85


@pytest.mark.asyncio
async def test_ui_delete_session_rejects_traversal_id(tmp_path: Path) -> None:
    server = create_server(session_store=SessionStore(tmp_path))
    payload = _extract_payload(
        await server.call_tool("magnitude_ui_delete_session", {"conversation_id": "../evil"})
    )
    assert payload["status"] == "error"
    assert payload["error"] == "invalid_conversation"


@pytest.mark.asyncio
async def test_wait_seconds_bounds_enforced(tmp_path: Path) -> None:
    server = create_server(session_store=SessionStore(tmp_path))
    for tool_name, args in (
        ("magnitude_task_status", {"task_id": "abc", "wait_seconds": -1}),
        ("magnitude_task_status", {"task_id": "abc", "wait_seconds": 301}),
        ("magnitude_invoke_subagent", {"prompt": "hi", "mode": "chat", "wait_seconds": 301}),
        ("magnitude_send_message", {"conversation_id": "c1", "message": "hi", "wait_seconds": -1}),
    ):
        payload = _extract_payload(await server.call_tool(tool_name, args))
        assert payload["status"] == "error"
        assert payload["error"] == "invalid_request"


@pytest.mark.asyncio
async def test_json_summary_forwards_custom_persona_sampling_hints(tmp_path: Path) -> None:
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    client.resolve_model = AsyncMock(return_value="m1")
    seen_kwargs: list[dict] = []

    async def fake_complete_text(model, prompt, instruction, **kwargs):
        seen_kwargs.append(kwargs)
        return '{"summary": "Brief answer."}'

    client.complete_text = fake_complete_text  # type: ignore[method-assign]
    server = create_server(magnitude_client=client, session_store=SessionStore(tmp_path))

    saved = _extract_payload(await server.call_tool("magnitude_save_persona", {
        "name": "Terse",
        "instructions": "Be brief.",
        "temperature": 0.25,
        "top_p": 0.8,
    }))
    persona_id = saved["persona"]["id"]

    res = _extract_payload(await server.call_tool("magnitude_invoke_subagent", {
        "prompt": "Summarize.",
        "mode": "chat",
        "output_mode": "json_summary",
        "persona_id": persona_id,
    }))
    assert res["status"] == "completed"
    assert seen_kwargs == [{"temperature": 0.25, "top_p": 0.8}]


@pytest.mark.asyncio
async def test_codemode_tools_registered_and_fail_open_when_offline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    respx_mock,
) -> None:
    import httpx

    # Lazy-init guarantee: invalid/remote MAGNITUDE_CODEMODE_URL must not crash create_server().
    monkeypatch.setenv("MAGNITUDE_CODEMODE_URL", "https://remote.example.com")
    monkeypatch.delenv("MAGNITUDE_ALLOW_REMOTE", raising=False)
    lazy_server = create_server(session_store=SessionStore(tmp_path / "lazy"))
    tool_names = {t.name for t in await lazy_server.list_tools()}
    assert {
        "magnitude_orchestrate_turn",
        "magnitude_search_capabilities",
        "magnitude_get_capability_details",
        "magnitude_execute_capability",
    } <= tool_names

    # Invalid env config still fails structured when a Codemode tool is actually invoked.
    bad_env_res = _extract_payload(
        await lazy_server.call_tool("magnitude_search_capabilities", {"query": "git"})
    )
    assert bad_env_res["status"] == "error"
    assert bad_env_res["error"] == "remote_endpoint_forbidden"

    # Loopback client with offline daemon returns structured error payloads and smart_routing fails open.
    monkeypatch.delenv("MAGNITUDE_CODEMODE_URL", raising=False)
    respx_mock.post("http://127.0.0.1:4319/orchestrate").mock(
        side_effect=httpx.ConnectError("connection refused")
    )
    respx_mock.post("http://127.0.0.1:4319/mcp").mock(
        side_effect=httpx.ConnectError("connection refused")
    )

    mag_client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    mag_client.resolve_model = AsyncMock(return_value="m1")

    async def fake_runner(req: AgentRunRequest) -> AgentRunResult:
        return AgentRunResult(conversation_id="conv-offline", model=req.model, text="ok")

    cm_client = CodemodeClient(base_url="http://127.0.0.1:4319")
    server = create_server(
        magnitude_client=mag_client,
        session_store=SessionStore(tmp_path / "offline"),
        runner=fake_runner,
        codemode_client=cm_client,
    )

    orch_err = _extract_payload(
        await server.call_tool("magnitude_orchestrate_turn", {"task": "inspect auth module"})
    )
    assert orch_err["status"] == "error"
    assert orch_err["error"] == "codemode_unreachable"

    search_err = _extract_payload(
        await server.call_tool("magnitude_search_capabilities", {"query": "git"})
    )
    assert search_err["status"] == "error"
    assert search_err["error"] == "codemode_unreachable"

    details_err = _extract_payload(
        await server.call_tool("magnitude_get_capability_details", {"capability_ids": ["git__status"]})
    )
    assert details_err["status"] == "error"
    assert details_err["error"] == "codemode_unreachable"

    # smart_routing=True must fail open when Codemode is unreachable.
    invoked = _extract_payload(
        await server.call_tool(
            "magnitude_invoke_subagent",
            {
                "prompt": "inspect auth module",
                "mode": "chat",
                "smart_routing": True,
                "wait_seconds": 5,
            },
        )
    )
    assert invoked["status"] == "completed"


@pytest.mark.asyncio
async def test_execute_capability_denied_in_readonly_with_zero_http_calls(
    tmp_path: Path,
    respx_mock,
) -> None:
    mcp_route = respx_mock.post("http://127.0.0.1:4319/mcp").respond(200, json={})
    cm_client = CodemodeClient(base_url="http://127.0.0.1:4319")
    server = create_server(
        session_store=SessionStore(tmp_path),
        codemode_client=cm_client,
    )

    for mode in ("readonly", "chat"):
        res = _extract_payload(
            await server.call_tool(
                "magnitude_execute_capability",
                {
                    "capability_id": "git__commit",
                    "arguments": {"message": "test"},
                    "mode": mode,
                    "approval_token": "tok-should-not-bypass",
                    "conversation_id": f"conv-{mode}",
                },
            )
        )
        assert res["status"] == "error"
        assert res["error"] == "capability_denied"
        assert "tok-should-not-bypass" not in json.dumps(res)

    assert not mcp_route.called

    audit = _extract_payload(
        await server.call_tool("magnitude_list_policy_audit", {"conversation_id": "conv-readonly"})
    )
    assert audit["status"] == "ok"
    assert len(audit["events"]) == 1
    assert audit["events"][0]["decision"] == "deny"
    assert audit["events"][0]["route"] == "codemode_gateway"
    assert audit["events"][0]["tool_name"] == "magnitude_execute_capability"


@pytest.mark.asyncio
async def test_execute_capability_requires_approval_token_in_coding_mode(
    tmp_path: Path,
    respx_mock,
) -> None:
    mcp_route = respx_mock.post("http://127.0.0.1:4319/mcp").respond(
        200,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "structuredContent": {"executionId": "exec_1", "status": "COMPLETED"}
            },
        },
    )
    cm_client = CodemodeClient(base_url="http://127.0.0.1:4319")
    server = create_server(
        session_store=SessionStore(tmp_path),
        codemode_client=cm_client,
    )

    for blank_token in (None, "", "   "):
        pending = _extract_payload(
            await server.call_tool(
                "magnitude_execute_capability",
                {
                    "capability_id": "git__status",
                    "arguments": {"repo": "."},
                    "mode": "coding",
                    "approval_token": blank_token,
                    "conversation_id": "conv-coding-ask",
                },
            )
        )
        assert pending["status"] == "pending_approval"
        assert pending["error"] == "approval_required"
        assert pending["capability_id"] == "git__status"

    assert not mcp_route.called

    # With explicit approval_token, executes once via Codemode /mcp and never leaks the token.
    secret_token = "op-approve-secret-xyz"
    executed = _extract_payload(
        await server.call_tool(
            "magnitude_execute_capability",
            {
                "capability_id": "git__status",
                "arguments": {"repo": "."},
                "mode": "coding",
                "approval_token": f"  {secret_token}  ",
                "conversation_id": "conv-coding-ask",
            },
        )
    )
    assert executed["status"] == "ok"
    assert executed["result"] == {"executionId": "exec_1", "status": "COMPLETED"}
    assert secret_token not in json.dumps(executed)

    assert mcp_route.call_count == 1
    sent_rpc = json.loads(mcp_route.calls.last.request.content)
    assert sent_rpc["method"] == "tools/call"
    assert sent_rpc["params"] == {
        "name": "execute",
        "arguments": {
            "mode": "single",
            "capability_id": "git__status",
            "arguments": {"repo": "."},
            "approval_token": secret_token,
        },
    }

    audit = _extract_payload(
        await server.call_tool("magnitude_list_policy_audit", {"conversation_id": "conv-coding-ask"})
    )
    assert audit["status"] == "ok"
    assert len(audit["events"]) == 4
    decisions = {(ev["decision"], ev["rule"]) for ev in audit["events"]}
    assert decisions == {("deny", "deny_approval_required"), ("allow", "allow_with_approval_token")}
    assert sum(1 for ev in audit["events"] if ev["decision"] == "deny") == 3
    assert sum(1 for ev in audit["events"] if ev["decision"] == "allow") == 1
    assert secret_token not in json.dumps(audit)


@pytest.mark.asyncio
async def test_invoke_subagent_smart_routing_attaches_capability_brief_without_mutating_system(
    tmp_path: Path,
    respx_mock,
) -> None:
    orch_route = respx_mock.post("http://127.0.0.1:4319/orchestrate").respond(
        200,
        json={
            "primaryDomain": "testing",
            "strategy": "workflow",
            "shouldPlanFirst": True,
            "selectedSkills": [{"name": "mcp-testing", "canonicalId": "skill::antigravity_plugins/mcp-testing"}],
            "selectedMcpTools": [{"canonicalId": "fastsh__run"}],
        },
    )

    store = SessionStore(tmp_path / "sessions")
    mag_client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    mag_client.resolve_model = AsyncMock(return_value="m1")
    mag_client.get_active_models = AsyncMock(return_value=["m1"])
    captured_requests: list[AgentRunRequest] = []

    conv_id = "conv-smart-" + ("0" * 24)

    async def fake_runner(req: AgentRunRequest) -> AgentRunResult:
        captured_requests.append(req)
        return AgentRunResult(conversation_id=conv_id, model=req.model, text="done")

    cm_client = CodemodeClient(base_url="http://127.0.0.1:4319")
    server = create_server(
        magnitude_client=mag_client,
        session_store=store,
        runner=fake_runner,
        codemode_client=cm_client,
    )

    # json_summary + smart_routing=True must fail fast with invalid_request and zero HTTP calls.
    bad_summary = _extract_payload(
        await server.call_tool(
            "magnitude_invoke_subagent",
            {
                "prompt": "Summarize test failures",
                "mode": "chat",
                "output_mode": "json_summary",
                "smart_routing": True,
            },
        )
    )
    assert bad_summary["status"] == "error"
    assert bad_summary["error"] == "invalid_request"
    assert not orch_route.called

    # Coding turn with smart_routing=True attaches capability_brief without mutating system_instructions.
    invoked = _extract_payload(
        await server.call_tool(
            "magnitude_invoke_subagent",
            {
                "prompt": "Inspect failing pytest cases in server/tests",
                "workspace": str(tmp_path),
                "mode": "coding",
                "system_instructions": "Base system prompt.",
                "smart_routing": True,
                "wait_seconds": 5,
            },
        )
    )
    assert invoked["status"] == "completed"
    assert orch_route.call_count == 1
    assert len(captured_requests) == 1

    req = captured_requests[0]
    assert req.smart_routing is True
    assert req.capability_brief is not None
    assert "<capability_brief>" in req.capability_brief
    assert "strategy: plan_first" in req.capability_brief
    assert "mcp-testing" in req.capability_brief
    assert req.system_instructions == "Base system prompt."
    assert "<capability_brief>" not in (req.system_instructions or "")
    cfg, _ = build_agent_config(req, store.save_dir)
    assert "<capability_brief>" not in (cfg.system_instructions or "")

    # Follow-up via magnitude_send_message with smart_routing=True also attaches brief cleanly.
    store.save_metadata(
        conv_id,
        {
            "model": "m1",
            "base_url": "http://127.0.0.1:10100/inference/v1",
            "workspace": str(tmp_path),
            "mode": "coding",
            "profile": "lightweight",
            "system_instructions": "Base system prompt.",
        },
    )
    sent = _extract_payload(
        await server.call_tool(
            "magnitude_send_message",
            {
                "conversation_id": conv_id,
                "message": "Run the focused test file now",
                "smart_routing": True,
                "wait_seconds": 5,
            },
        )
    )
    assert sent["status"] == "completed"
    assert orch_route.call_count == 2
    assert len(captured_requests) == 2
    follow_req = captured_requests[1]
    assert follow_req.smart_routing is True
    assert follow_req.capability_brief is not None
    assert "<capability_brief>" in follow_req.capability_brief
    assert follow_req.system_instructions == "Base system prompt."


@pytest.mark.asyncio
async def test_codemode_discovery_tools_clamp_limits_and_preserve_smoke_tool_meta(
    tmp_path: Path,
    respx_mock,
) -> None:
    import sys

    orch_route = respx_mock.post("http://127.0.0.1:4319/orchestrate").respond(
        200,
        json={"primaryDomain": "coding", "strategy": "direct"},
    )
    mcp_route = respx_mock.post("http://127.0.0.1:4319/mcp").respond(
        200,
        json={"jsonrpc": "2.0", "id": 1, "result": {"structuredContent": {"items": []}}},
    )

    server = create_server(
        session_store=SessionStore(tmp_path),
        codemode_client=CodemodeClient(base_url="http://127.0.0.1:4319"),
    )

    orch = _extract_payload(
        await server.call_tool(
            "magnitude_orchestrate_turn",
            {
                "task": "check repo",
                "mode": "readonly",
                "workspace": str(tmp_path),
                "max_skills": 99,
                "max_tools": 0,
            },
        )
    )
    assert orch["status"] == "ok"
    assert "strategy: direct" in orch["brief"]
    orch_sent = json.loads(orch_route.calls.last.request.content)
    assert orch_sent == {
        "task": "check repo",
        "surface": "agent",
        "workspaceHints": {"hasSourceRepo": True},
        "maxSkills": 10,
        "maxTools": 1,
    }

    search = _extract_payload(
        await server.call_tool(
            "magnitude_search_capabilities",
            {"query": "git", "limit": 100, "include_cold": False},
        )
    )
    assert search["status"] == "ok"
    search_sent = json.loads(mcp_route.calls.last.request.content)
    assert search_sent["params"] == {
        "name": "search_capabilities",
        "arguments": {"query": "git", "limit": 25, "include_cold": False},
    }

    ids = [f"srv__t{i}" for i in range(25)]
    details = _extract_payload(
        await server.call_tool(
            "magnitude_get_capability_details",
            {"capability_ids": ids, "include_raw_schema": True},
        )
    )
    assert details["status"] == "ok"
    details_sent = json.loads(mcp_route.calls.last.request.content)
    assert details_sent["params"] == {
        "name": "get_capability_details",
        "arguments": {"capability_ids": ids[:20], "include_raw_schema": True},
    }

    # Verify smoke_mcp_e2e.TOOL_META matches server tool metadata (preserving single UI entrypoint).
    scripts_dir = str(Path(__file__).resolve().parent.parent / "scripts")
    sys.path.insert(0, scripts_dir)
    try:
        import smoke_mcp_e2e  # type: ignore[import-not-found]
    finally:
        sys.path.remove(scripts_dir)

    actual_meta = {t.name: t.meta or {} for t in await server.list_tools()}
    assert actual_meta == smoke_mcp_e2e.TOOL_META


@pytest.mark.asyncio
async def test_repo_map_and_compact_context_mcp_tools(tmp_path: Path) -> None:
    workspace = tmp_path / "repo"
    workspace.mkdir()
    (workspace / "hub.py").write_text("def shared():\n    return 1\n", encoding="utf-8")
    (workspace / "user.py").write_text("import hub\n", encoding="utf-8")

    store = SessionStore(tmp_path / "sessions")
    conv_id = "conv-compact-1"
    store.save_metadata(conv_id, {"model": "m1", "mode": "coding"})
    for idx in range(6):
        store.append_turn(
            conv_id,
            {
                "prompt": f"Prompt {idx} " + ("word " * 20),
                "text": f"Reply {idx} " + ("answer " * 20),
                "tool_calls": [{"name": "list_dir"}],
            },
        )

    corrupt_id = "conv-corrupt"
    store.save_metadata(corrupt_id, {"model": "m1", "mode": "coding"})
    (store.save_dir / f"{corrupt_id}.transcript.json").write_text("{not-json", encoding="utf-8")

    server = create_server(session_store=store)

    ok_map = _extract_payload(
        await server.call_tool(
            "magnitude_repo_map",
            {"workspace": str(workspace), "limit": 999},
        )
    )
    assert ok_map["status"] == "ok"
    assert ok_map["files"][0]["path"] == "hub.py"
    assert "Repository map" in ok_map["rendered"]

    bad_map = _extract_payload(
        await server.call_tool(
            "magnitude_repo_map",
            {"workspace": "relative/path"},
        )
    )
    assert bad_map["status"] == "error"
    assert bad_map["error"] == "invalid_workspace"

    ok_compact = _extract_payload(
        await server.call_tool(
            "magnitude_compact_context",
            {"conversation_id": conv_id, "keep_recent": 99, "max_chars": 50},
        )
    )
    assert ok_compact["status"] == "ok"
    assert ok_compact["conversation_id"] == conv_id
    # keep_recent clamped to 50 (>= 6 turns) -> 0 compacted
    assert ok_compact["compacted_count"] == 0
    assert len(ok_compact["kept_turns"]) == 6

    compacted = _extract_payload(
        await server.call_tool(
            "magnitude_compact_context",
            {"conversation_id": conv_id, "keep_recent": 2, "max_chars": 50},
        )
    )
    assert compacted["status"] == "ok"
    assert compacted["compacted_count"] == 4
    assert len(compacted["kept_turns"]) == 2
    # max_chars clamped to >= 200
    assert len(compacted["summary"]) <= 200

    missing = _extract_payload(
        await server.call_tool(
            "magnitude_compact_context",
            {"conversation_id": "does-not-exist"},
        )
    )
    assert missing["status"] == "error"
    assert missing["error"] == "unknown_conversation"

    unsafe = _extract_payload(
        await server.call_tool(
            "magnitude_compact_context",
            {"conversation_id": "../escape"},
        )
    )
    assert unsafe["status"] == "error"

    corrupt = _extract_payload(
        await server.call_tool(
            "magnitude_compact_context",
            {"conversation_id": corrupt_id},
        )
    )
    assert corrupt["status"] == "error"
    assert corrupt["error"] == "corrupt_session"
