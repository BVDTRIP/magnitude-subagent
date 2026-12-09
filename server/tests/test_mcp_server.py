"""Tests for magnitude_subagent.main (MCPServer tools & stdio safety)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from magnitude_subagent.agent_runner import AgentRunRequest, AgentRunResult, SessionStore
from magnitude_subagent.magnitude_client import MagnitudeClient, MagnitudeError
from magnitude_subagent.main import create_server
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
async def test_create_server_registers_six_tools_with_zero_stdout(tmp_path, capsys):
    server = create_server(
        magnitude_client=MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1"),
        task_manager=TaskManager(max_concurrent=1),
        session_store=SessionStore(tmp_path),
    )
    tools = await server.list_tools()
    names = {t.name for t in tools}
    assert names == {
        "magnitude_status",
        "magnitude_load_model",
        "magnitude_invoke_subagent",
        "magnitude_send_message",
        "magnitude_task_status",
        "magnitude_cancel_task",
        "magnitude_open_chat",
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
