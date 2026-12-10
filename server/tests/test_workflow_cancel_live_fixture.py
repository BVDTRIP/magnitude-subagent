"""Real worker cancellation against a held, synthetic loopback HTTP request."""
from __future__ import annotations

import asyncio
import json
import os
from unittest.mock import AsyncMock

import pytest

from magnitude_subagent.agent_runner import SessionStore
from magnitude_subagent.main import create_server
from magnitude_subagent.magnitude_client import MagnitudeClient
from magnitude_subagent.task_manager import TaskManager
from test_mcp_server import _extract_payload


@pytest.mark.parametrize("component,tool", [
    ("DEEPAGENTS", "magnitude_deepagents_plan"),
    ("MCP_AGENT", "magnitude_mcp_agent_review"),
])
async def test_worker_cancel_closes_local_connection(tmp_path, monkeypatch, component, tool):
    root = os.environ.get(f"MAGNITUDE_TEST_{component}_ROOT")
    if not root:
        pytest.skip("Pinned upstream environment not supplied")
    monkeypatch.setenv(f"MAGNITUDE_{component}_ROOT", root)
    monkeypatch.setattr("magnitude_subagent.magnitude_client.getproxies", lambda: {})
    received, disconnected = asyncio.Event(), asyncio.Event()
    errors, requests = [], []

    async def fixture(reader, writer):
        try:
            headers = await reader.readuntil(b"\r\n\r\n")
            first, *lines = headers.decode("latin1").split("\r\n")
            headers = dict(line.split(": ", 1) for line in lines if ": " in line)
            size = int(next((v for k, v in headers.items() if k.lower() == "content-length"), "0"))
            body = json.loads(await reader.readexactly(size))
            requests.append(body)
            assert first.startswith("POST /v1/chat/completions ")
            assert body["model"] == "fixture-local"
            received.set()
            try:
                assert await reader.read() == b""
            except ConnectionResetError:
                pass
            disconnected.set()
        except Exception as exc:
            errors.append(exc)
            received.set()
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except ConnectionResetError:
                if not disconnected.is_set():
                    raise

    endpoint = await asyncio.start_server(fixture, "127.0.0.1", 0)
    async with endpoint:
        port = endpoint.sockets[0].getsockname()[1]
        client = MagnitudeClient(base_url=f"http://127.0.0.1:{port}/v1", api_key="")
        client.resolve_model = AsyncMock(return_value="fixture-local")
        tm = TaskManager(max_concurrent=3, max_idle_seconds=90)
        server = create_server(magnitude_client=client, task_manager=tm, session_store=SessionStore(tmp_path))
        try:
            started = _extract_payload(await server.call_tool(tool, {"prompt": "Fixture", "wait_seconds": 0}))
            assert started["status"] == "running"
            await asyncio.wait_for(received.wait(), 30)
            assert not errors
            busy = _extract_payload(await server.call_tool(tool, {"prompt": "Other", "wait_seconds": 0}))
            assert busy["status"] == "busy"
            result = await asyncio.wait_for(tm.cancel_task(started["task_id"]), 20)
            assert result["status"] == "cancelled"
            await asyncio.wait_for(disconnected.wait(), 10)
            assert tm.has_active_tasks() is None
            assert len(requests) == 1 and not errors
        finally:
            await tm.shutdown_all()
