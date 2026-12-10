"""Opt-in real Deep Agents integration against a scripted local HTTP fixture."""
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


@pytest.mark.skipif(not os.environ.get("MAGNITUDE_TEST_DEEPAGENTS_ROOT"), reason="Pinned upstream Deep Agents environment not supplied")
async def test_real_deepagents_virtual_files(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGNITUDE_DEEPAGENTS_ROOT", os.environ["MAGNITUDE_TEST_DEEPAGENTS_ROOT"])
    monkeypatch.setattr("magnitude_subagent.magnitude_client.getproxies", lambda: {})
    requests, errors = [], []
    brief = "Fixture requirement: preserve the blue marker."
    plan = "1. Preserve blue marker. 2. Verify it."
    expected = [
        ("read_file", {"file_path": "/brief.txt"}),
        ("write_file", {"file_path": "/plan.txt", "content": plan}),
        ("read_file", {"file_path": "/plan.txt"}),
    ]

    async def fixture(reader, writer):
        try:
            headers = await reader.readuntil(b"\r\n\r\n")
            first, *lines = headers.decode("latin1").split("\r\n")
            headers = dict(line.split(": ", 1) for line in lines if ": " in line)
            size = int(next((v for k, v in headers.items() if k.lower() == "content-length"), "0"))
            body = json.loads(await reader.readexactly(size))
            index = len(requests)
            requests.append(body)
            assert first.startswith("POST /v1/chat/completions ")
            assert body["model"] == "fixture-local"
            assert {tool["function"]["name"] for tool in body["tools"]} == {"ls", "read_file", "write_file"}
            if index == 1:
                assert any(brief in str(m.get("content")) for m in body["messages"] if m["role"] == "tool")
            if index == 3:
                assert any(plan in str(m.get("content")) for m in body["messages"] if m["role"] == "tool")
            message = {"role": "assistant", "content": plan}
            finish = "stop"
            if index < len(expected):
                name, arguments = expected[index]
                message = {"role": "assistant", "content": None, "tool_calls": [
                    {"id": f"fixture-{index}", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}},
                ]}
                finish = "tool_calls"
            result = {
                "id": f"fixture-{index}", "object": "chat.completion", "created": 1, "model": "fixture-local",
                "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
            }
            raw = json.dumps(result).encode()
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: " + str(len(raw)).encode() + b"\r\n\r\n" + raw)
            await writer.drain()
        except Exception as exc:
            errors.append(exc)
        finally:
            writer.close()
            await writer.wait_closed()

    endpoint = await asyncio.start_server(fixture, "127.0.0.1", 0)
    async with endpoint:
        port = endpoint.sockets[0].getsockname()[1]
        client = MagnitudeClient(base_url=f"http://127.0.0.1:{port}/v1", api_key="")
        client.resolve_model = AsyncMock(return_value="fixture-local")
        tm = TaskManager(max_concurrent=3, max_idle_seconds=90)
        server = create_server(magnitude_client=client, task_manager=tm, session_store=SessionStore(tmp_path))
        try:
            first = _extract_payload(await server.call_tool("magnitude_deepagents_plan", {"prompt": brief, "wait_seconds": 0}))
            assert first["status"] == "running"
            result = await tm.get_status(first["task_id"], wait_seconds=60)
            assert not errors, errors
            assert result["status"] == "completed", (result, len(requests))
            assert result["text"] == plan
            assert [call["name"] for call in result["tool_calls"]] == ["read_file", "write_file", "read_file"]
            assert all(call["status"] == "success" for call in result["tool_calls"])
            assert len(requests) == 4
            assert not (tmp_path / "plan.txt").exists()
        finally:
            await tm.shutdown_all()
