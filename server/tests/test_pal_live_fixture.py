"""Opt-in real upstream stdio/HTTP test. Never contacts a Magnitude model."""
from __future__ import annotations

import asyncio
import json
import os
from unittest.mock import AsyncMock

import pytest

from magnitude_subagent.agent_runner import SessionStore
from magnitude_subagent.main import create_server
from magnitude_subagent.magnitude_client import MagnitudeClient
from magnitude_subagent import pal_adapter
from magnitude_subagent.task_manager import TaskManager
from test_mcp_server import _extract_payload
from magnitude_subagent.pal_adapter import PINNED_GGUF_MODEL


@pytest.mark.skipif(not os.environ.get("MAGNITUDE_TEST_PAL_ROOT"), reason="Pinned upstream PAL environment not supplied")
async def test_real_pal_managed_chat_and_cancellation(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGNITUDE_PAL_ROOT", os.environ["MAGNITUDE_TEST_PAL_ROOT"])
    monkeypatch.setattr("magnitude_subagent.magnitude_client.getproxies", lambda: {})
    requests = []
    errors = []
    received = asyncio.Event()
    disconnected = asyncio.Event()
    hold = False
    pal_result = []
    original_response = pal_adapter._response

    def inspect_response(result, expected_model):
        body = json.loads(result.content[0].text) if result.content else {}
        pal_result.append({key: body.get(key) for key in ("status", "metadata", "error")})
        return original_response(result, expected_model)

    monkeypatch.setattr(pal_adapter, "_response", inspect_response)

    async def fixture(reader, writer):
        try:
            headers = await reader.readuntil(b"\r\n\r\n")
            first, *lines = headers.decode("latin1").split("\r\n")
            headers = dict(line.split(": ", 1) for line in lines if ": " in line)
            size = int(next((v for k, v in headers.items() if k.lower() == "content-length"), "0"))
            body = json.loads(await reader.readexactly(size))
            requests.append(body)
            assert first.startswith("POST /v1/chat/completions ")
            assert body["model"] == PINNED_GGUF_MODEL
            assert not body.get("tools")
            received.set()
            if hold:
                try:
                    assert await reader.read() == b""
                except ConnectionResetError:
                    # Windows may reset the TCP connection when its owning process exits.
                    pass
                disconnected.set()
                return
            result = {
                "id": "fixture", "object": "chat.completion", "created": 1, "model": PINNED_GGUF_MODEL,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "PAL fixture reply, no inference."}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
            }
            raw = json.dumps(result).encode()
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: " + str(len(raw)).encode() + b"\r\n\r\n" + raw)
            await writer.drain()
        except Exception as exc:
            errors.append(exc)
            received.set()
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except ConnectionResetError:
                if not hold or not disconnected.is_set():
                    raise

    endpoint = await asyncio.start_server(fixture, "127.0.0.1", 0)
    async with endpoint:
        port = endpoint.sockets[0].getsockname()[1]
        client = MagnitudeClient(base_url=f"http://127.0.0.1:{port}/v1", api_key="")
        client.resolve_model = AsyncMock(return_value=PINNED_GGUF_MODEL)
        tm = TaskManager(max_concurrent=3, max_idle_seconds=60)
        server = create_server(magnitude_client=client, task_manager=tm, session_store=SessionStore(tmp_path))
        try:
            first = _extract_payload(await server.call_tool("magnitude_pal_chat", {"prompt": "Give a short answer.", "wait_seconds": 0}))
            assert first["status"] == "running"
            result = await tm.get_status(first["task_id"], wait_seconds=30)
            assert result["status"] == "completed", {"task": result, "pal_result": pal_result}
            assert "PAL fixture reply, no inference." in result["text"]
            assert len(requests) == 1 and not errors
            hold = True
            received.clear()
            second = _extract_payload(await server.call_tool("magnitude_pal_chat", {"prompt": "Hold this test.", "wait_seconds": 0}))
            await asyncio.wait_for(received.wait(), 30)
            assert not errors
            third = _extract_payload(await server.call_tool("magnitude_pal_chat", {"prompt": "Must not run", "wait_seconds": 0}))
            assert third["status"] == "busy"
            cancelled = await asyncio.wait_for(tm.cancel_task(second["task_id"]), 20)
            assert cancelled["status"] == "cancelled"
            await asyncio.wait_for(disconnected.wait(), 10)
            assert tm.has_active_tasks() is None
            assert len(requests) == 2 and not errors
        finally:
            await tm.shutdown_all()
