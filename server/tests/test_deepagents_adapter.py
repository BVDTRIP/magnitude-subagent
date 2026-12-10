import asyncio
from unittest.mock import AsyncMock

import pytest

from magnitude_subagent import deepagents_adapter
from magnitude_subagent.agent_runner import SessionStore
from magnitude_subagent.main import create_server
from magnitude_subagent.magnitude_client import MagnitudeClient, MagnitudeError
from magnitude_subagent.task_manager import TaskManager
from magnitude_subagent.workflow_process import WorkerError
from test_mcp_server import _extract_payload


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr("magnitude_subagent.magnitude_client.getproxies", lambda: {})
    return MagnitudeClient(base_url="http://127.0.0.1:10100/v1", api_key="")


def test_validation(client, monkeypatch):
    assert deepagents_adapter.validate_request(client, "test") == client.base_url
    for value in ("", " ", "a" * 8193, "\ud800"):
        with pytest.raises(MagnitudeError):
            deepagents_adapter.validate_request(client, value)
    monkeypatch.setenv("MAGNITUDE_ALLOW_REMOTE", "1")
    with pytest.raises(MagnitudeError, match="deepagents_endpoint_blocked"):
        deepagents_adapter.validate_request(MagnitudeClient(base_url="http://example.invalid:10100/v1"), "test")


async def test_missing_runtime_no_model_discovery(tmp_path, monkeypatch, client):
    monkeypatch.delenv("MAGNITUDE_DEEPAGENTS_ROOT", raising=False)
    client.resolve_model = AsyncMock(side_effect=AssertionError("no discovery"))
    server = create_server(magnitude_client=client, session_store=SessionStore(tmp_path))
    response = _extract_payload(await server.call_tool("magnitude_deepagents_plan", {"prompt": "fixture"}))
    assert response["error"] == "deepagents_unavailable"
    client.resolve_model.assert_not_awaited()


async def test_exclusive_managed_deepagents_task(tmp_path, monkeypatch, client):
    monkeypatch.setattr(deepagents_adapter, "configured_runtime", lambda: tmp_path / "python")
    client.resolve_model = AsyncMock(return_value="fixture-local")
    entered, cleaned = asyncio.Event(), asyncio.Event()

    async def run(req, client, python, on_progress):
        assert not req.workspace and not req.allow_shell and not req.enable_subagents
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleaned.set()

    monkeypatch.setattr(deepagents_adapter, "run_deepagents_plan", run)
    tm = TaskManager(max_concurrent=3)
    server = create_server(magnitude_client=client, task_manager=tm, session_store=SessionStore(tmp_path))
    try:
        first = _extract_payload(await server.call_tool("magnitude_deepagents_plan", {"prompt": "fixture", "wait_seconds": 0}))
        await asyncio.wait_for(entered.wait(), 2)
        assert first["status"] == "running"
        second = _extract_payload(await server.call_tool("magnitude_deepagents_plan", {"prompt": "other", "wait_seconds": 0}))
        assert second["status"] == "busy"
        assert (await tm.cancel_task(first["task_id"]))["status"] == "cancelled"
        assert cleaned.is_set()
        assert tm.has_active_tasks() is None
    finally:
        await tm.shutdown_all()


async def test_worker_failure_exposes_stage_without_child_details(tmp_path, monkeypatch, client):
    async def fail(*args, **kwargs):
        raise WorkerError("model_call", "worker_exception")

    monkeypatch.setattr(deepagents_adapter, "run_worker", fail)
    req = deepagents_adapter.AgentRunRequest(prompt="safe fixture", model="fixture",
                                             base_url=client.base_url, mode="chat", allow_shell=False)
    with pytest.raises(RuntimeError, match=r"stage=model_call code=worker_exception") as caught:
        await deepagents_adapter.run_deepagents_plan(req, client, tmp_path / "python")
    assert "prompt" not in str(caught.value)
    assert "secret" not in str(caught.value)
