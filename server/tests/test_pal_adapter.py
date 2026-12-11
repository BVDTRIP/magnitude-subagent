import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from magnitude_subagent import pal_adapter
from magnitude_subagent.agent_runner import AgentRunResult, SessionStore
from magnitude_subagent.main import create_server
from magnitude_subagent.magnitude_client import MagnitudeClient, MagnitudeError
from magnitude_subagent.task_manager import TaskManager
from test_mcp_server import _extract_payload


@pytest.fixture
def local_client(monkeypatch):
    monkeypatch.setattr("magnitude_subagent.magnitude_client.getproxies", lambda: {})
    return MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1", api_key="")


def test_local_request_boundary(local_client, monkeypatch):
    assert pal_adapter.validate_request(local_client, "test") == local_client.base_url
    for prompt in ("", " ", "a" * 8193, "\ud800"):
        with pytest.raises(MagnitudeError):
            pal_adapter.validate_request(local_client, prompt)
    monkeypatch.setenv("MAGNITUDE_ALLOW_REMOTE", "1")
    for url in ("http://localhost:10100/v1", "https://127.0.0.1:10100/v1", "http://example.invalid:10100/v1"):
        with pytest.raises(MagnitudeError, match="pal_endpoint_blocked"):
            pal_adapter.validate_request(MagnitudeClient(base_url=url), "test")


def test_registry_and_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "external-fixture")
    env = pal_adapter._environment(tmp_path, "http://127.0.0.1:10100/v1", "ready", "local-key")
    assert "OPENAI_API_KEY" not in env
    assert env["CUSTOM_API_KEY"] == "local-key"
    model = json.loads((tmp_path / "models.json").read_text())["models"][0]
    assert model["allow_code_generation"] is False
    assert model["supports_function_calling"] is False
    assert "codereview" in env["DISABLED_TOOLS"].split(",")
    with pytest.raises(MagnitudeError, match="pal_model_unsupported"):
        pal_adapter._environment(tmp_path, "http://127.0.0.1:10100/v1", "ready:option", None)


def test_pinned_gguf_identifier_is_preserved_in_custom_registry(tmp_path):
    model_id = pal_adapter.PINNED_GGUF_MODEL
    env = pal_adapter._environment(tmp_path, "http://127.0.0.1:10100/v1", model_id, None)
    registry = json.loads((tmp_path / "models.json").read_text())
    assert registry["models"][0]["model_name"] == model_id
    assert registry["models"][0]["aliases"] == [pal_adapter.PINNED_GGUF_MODEL_ALIAS]
    assert env["CUSTOM_MODEL_NAME"] == model_id
    assert env["DEFAULT_MODEL"] == model_id
    with pytest.raises(MagnitudeError, match="pal_model_unsupported"):
        pal_adapter._environment(tmp_path, "http://127.0.0.1:10100/v1", "hf:other/model.gguf", None)


async def test_pinned_gguf_uses_only_registered_alias_at_pal_boundary(tmp_path, monkeypatch, local_client):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from mcp.types import CallToolResult, TextContent

    model_id = pal_adapter.PINNED_GGUF_MODEL
    seen = []
    monkeypatch.setattr(pal_adapter, "_snapshot", AsyncMock())

    @asynccontextmanager
    async def transport(params, errlog=None):
        yield object(), object()

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def initialize(self):
            return SimpleNamespace(server_info=SimpleNamespace(name="PAL", version=pal_adapter.PAL_VERSION))

        async def list_tools(self):
            return SimpleNamespace(tools=[SimpleNamespace(name=name) for name in pal_adapter.PAL_TOOLS])

        async def call_tool(self, name, args):
            assert name == "chat"
            seen.append(args["model"])
            body = {"status": "success", "content": "fixture", "metadata": {
                "provider_used": "custom", "model_used": pal_adapter.PINNED_GGUF_MODEL_ALIAS, "tool_name": "chat"}}
            return CallToolResult(content=[TextContent(type="text", text=json.dumps(body))])

    monkeypatch.setattr(pal_adapter, "stdio_client", transport)
    monkeypatch.setattr(pal_adapter, "ClientSession", lambda *args: Session())
    req = pal_adapter.AgentRunRequest(prompt="offline fixture", model=model_id,
                                      base_url=local_client.base_url, mode="chat", allow_shell=False)
    result = await pal_adapter.run_pal_chat(req, local_client, tmp_path, tmp_path / "python")
    assert result.model == model_id
    assert seen == [pal_adapter.PINNED_GGUF_MODEL_ALIAS]


async def test_pal_provider_failure_exposes_stage_without_error_details(tmp_path, monkeypatch, local_client):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace

    monkeypatch.setattr(pal_adapter, "_snapshot", AsyncMock())

    @asynccontextmanager
    async def transport(params, errlog=None):
        yield object(), object()

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def initialize(self):
            return SimpleNamespace(server_info=SimpleNamespace(name="PAL", version=pal_adapter.PAL_VERSION))

        async def list_tools(self):
            return SimpleNamespace(tools=[SimpleNamespace(name=name) for name in pal_adapter.PAL_TOOLS])

        async def call_tool(self, name, args):
            raise RuntimeError("provider body prompt=private api_key=secret-value")

    monkeypatch.setattr(pal_adapter, "stdio_client", transport)
    monkeypatch.setattr(pal_adapter, "ClientSession", lambda *args: Session())
    req = pal_adapter.AgentRunRequest(prompt="safe fixture", model="fixture",
                                      base_url=local_client.base_url, mode="chat", allow_shell=False)
    with pytest.raises(RuntimeError, match="stage=provider_call") as caught:
        await pal_adapter.run_pal_chat(req, local_client, tmp_path, tmp_path / "python")
    assert "private" not in str(caught.value)
    assert "secret-value" not in str(caught.value)


async def test_missing_runtime_precedes_model_discovery(tmp_path, monkeypatch, local_client):
    monkeypatch.delenv("MAGNITUDE_PAL_ROOT", raising=False)
    local_client.resolve_model = AsyncMock(side_effect=AssertionError("no discovery"))
    server = create_server(magnitude_client=local_client, session_store=SessionStore(tmp_path))
    result = _extract_payload(await server.call_tool("magnitude_pal_chat", {"prompt": "test"}))
    assert result["error"] == "pal_unavailable"
    local_client.resolve_model.assert_not_awaited()


async def test_managed_pal_admission_and_cancel(tmp_path, monkeypatch, local_client):
    monkeypatch.setattr(pal_adapter, "configured_runtime", lambda: (tmp_path, tmp_path / "python"))
    local_client.resolve_model = AsyncMock(return_value="ready")
    entered = asyncio.Event()
    cleaned = asyncio.Event()

    async def run(req, client, source, python, on_progress):
        assert req.mode == "chat" and req.model == "ready" and not req.allow_shell
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleaned.set()

    monkeypatch.setattr(pal_adapter, "run_pal_chat", run)
    tm = TaskManager(max_concurrent=1)
    server = create_server(magnitude_client=local_client, task_manager=tm, session_store=SessionStore(tmp_path))
    first = _extract_payload(await server.call_tool("magnitude_pal_chat", {"prompt": "test", "wait_seconds": 0}))
    assert first["status"] == "running"
    await asyncio.wait_for(entered.wait(), 2)
    second = _extract_payload(await server.call_tool("magnitude_pal_chat", {"prompt": "other", "wait_seconds": 0}))
    assert second["status"] == "busy"
    local_client.resolve_model.assert_awaited_once_with(None, auto_load=False)
    result = await tm.cancel_task(first["task_id"])
    assert result["status"] == "cancelled" and cleaned.is_set()
    assert tm.has_active_tasks() is None


def test_upstream_continuation_available_is_successful_single_turn():
    from mcp.types import CallToolResult, TextContent
    body = {"status": "continuation_available", "content": "Fixture reply.",
            "metadata": {"provider_used": "custom", "model_used": "ready", "tool_name": "chat"},
            "continuation_offer": {"continuation_id": "unused"}}
    result = CallToolResult(content=[TextContent(type="text", text=json.dumps(body))])
    assert pal_adapter._response(result, "ready") == "Fixture reply."


@pytest.mark.parametrize("provider,model,status", [
    ("openai", "ready", "success"), ("custom", "other", "success"), ("custom", "ready", "error"),
])
def test_upstream_response_identity_required(provider, model, status):
    from mcp.types import CallToolResult, TextContent
    body = {"status": status, "content": "Fixture reply.",
            "metadata": {"provider_used": provider, "model_used": model, "tool_name": "chat"}}
    result = CallToolResult(content=[TextContent(type="text", text=json.dumps(body))])
    with pytest.raises(RuntimeError):
        pal_adapter._response(result, "ready")
