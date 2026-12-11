"""Opt-in native MCP Agent workflow with a scripted loopback HTTP provider."""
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


@pytest.mark.skipif(not os.environ.get("MAGNITUDE_TEST_MCP_AGENT_ROOT"), reason="Pinned upstream MCP Agent environment not supplied")
@pytest.mark.parametrize("model", [
    "fixture-local",
    "hf:unsloth/Qwen3.5-4B-MTP-GGUF/Qwen3.5-4B-UD-Q4_K_XL.gguf",
])
async def test_real_mcp_agent_fanout_fanin(tmp_path, monkeypatch, model):
    monkeypatch.setenv("MAGNITUDE_MCP_AGENT_ROOT", os.environ["MAGNITUDE_TEST_MCP_AGENT_ROOT"])
    monkeypatch.setattr("magnitude_subagent.magnitude_client.getproxies", lambda: {})
    requests, errors = [], []
    findings = {
        "security": "SECURITY fixture: validate input.",
        "api": "API fixture: verify contract.",
        "tests": "TESTS fixture: cover negative path.",
    }
    summary = "SYNTHESIS fixture: validate input, verify contract, cover negative path."
    active = 0

    async def fixture(reader, writer):
        nonlocal active
        active += 1
        try:
            assert active == 1, "Overlapping provider calls"
            headers = await reader.readuntil(b"\r\n\r\n")
            first, *lines = headers.decode("latin1").split("\r\n")
            headers = dict(line.split(": ", 1) for line in lines if ": " in line)
            size = int(next((v for k, v in headers.items() if k.lower() == "content-length"), "0"))
            body = json.loads(await reader.readexactly(size))
            assert first.startswith("POST /v1/chat/completions ")
            assert body["model"] == model
            if model.startswith("hf:"):
                assert body["reasoning_effort"] == "none"
                assert body["max_tokens"] == 768
            assert not body.get("tools")
            messages = body["messages"]
            system = " ".join(str(m.get("content")) for m in messages if m["role"] == "system")
            if "Synthesize the three reviews" in system:
                stage = "synthesis"
                assert all(value in json.dumps(messages) for value in findings.values())
                text = summary
            elif "security defects" in system:
                stage = "security"
                text = findings[stage]
            elif "API contracts" in system:
                stage = "api"
                text = findings[stage]
            elif "test coverage" in system:
                stage = "tests"
                text = findings[stage]
            else:
                raise AssertionError(f"Unknown review stage: {system}")
            requests.append(stage)
            result = {
                "id": f"fixture-{stage}", "object": "chat.completion", "created": 1, "model": model,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
            }
            raw = json.dumps(result).encode()
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\nContent-Length: " + str(len(raw)).encode() + b"\r\n\r\n" + raw)
            await writer.drain()
        except Exception as exc:
            errors.append(exc)
        finally:
            active -= 1
            writer.close()
            await writer.wait_closed()

    endpoint = await asyncio.start_server(fixture, "127.0.0.1", 0)
    async with endpoint:
        port = endpoint.sockets[0].getsockname()[1]
        client = MagnitudeClient(base_url=f"http://127.0.0.1:{port}/v1", api_key="")
        client.resolve_model = AsyncMock(return_value=model)
        tm = TaskManager(max_concurrent=3, max_idle_seconds=90)
        server = create_server(magnitude_client=client, task_manager=tm, session_store=SessionStore(tmp_path))
        try:
            first = _extract_payload(await server.call_tool("magnitude_mcp_agent_review", {"prompt": "Review this harmless fixture.", "wait_seconds": 0}))
            assert first["status"] == "running"
            result = await tm.get_status(first["task_id"], wait_seconds=60)
            assert not errors, errors
            assert result["status"] == "completed", (result, requests)
            assert result["text"] == summary
            assert sorted(requests[:3]) == ["api", "security", "tests"]
            assert requests[3:] == ["synthesis"]
        finally:
            await tm.shutdown_all()
