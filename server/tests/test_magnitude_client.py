"""Tests for magnitude_subagent.magnitude_client."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from magnitude_subagent.magnitude_client import MagnitudeClient, MagnitudeError


@pytest.mark.asyncio
async def test_catalog_without_cli_does_not_confirm_readiness(respx_mock):
    respx_mock.get("http://127.0.0.1:10100/inference/v1/models").respond(
        200, json={"data": [{"id": "hf:qwen3.5-9b"}]}
    )
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    client._list_cli_models = AsyncMock(return_value=None)
    assert await client.get_active_models() == []
    status = await client.get_status()
    assert status["default_model"] is None
    assert status["model_readiness"] == "unknown"
    assert status["installed_models"] == [{"id": "hf:qwen3.5-9b", "status": "Unknown"}]


@pytest.mark.asyncio
async def test_get_active_models_unreachable_raises_typed_error(respx_mock):
    respx_mock.get("http://127.0.0.1:10100/inference/v1/models").mock(
        side_effect=httpx.ConnectError("connection refused")
    )
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    with pytest.raises(MagnitudeError) as exc:
        await client.get_active_models()
    assert exc.value.code == "magnitude_unreachable"


@pytest.mark.asyncio
async def test_resolve_model_defaults_to_active_model(respx_mock):
    respx_mock.get("http://127.0.0.1:10100/inference/v1/models").respond(
        200, json={"data": [{"id": "model-a"}]}
    )
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    client._list_cli_models = AsyncMock(return_value=[{"id": "model-a", "status": "Ready"}])
    assert await client.resolve_model(None, auto_load=False) == "model-a"


@pytest.mark.asyncio
async def test_resolve_model_errors_when_no_active_model(respx_mock):
    respx_mock.get("http://127.0.0.1:10100/inference/v1/models").respond(
        200, json={"data": []}
    )
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    client._list_cli_models = AsyncMock(return_value=None)
    with pytest.raises(MagnitudeError) as exc:
        await client.resolve_model(None, auto_load=False)
    assert exc.value.code == "no_active_model"


@pytest.mark.asyncio
async def test_resolve_model_refuses_silent_switch_when_auto_load_false(respx_mock):
    respx_mock.get("http://127.0.0.1:10100/inference/v1/models").respond(
        200, json={"data": [{"id": "model-a"}]}
    )
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    client._list_cli_models = AsyncMock(return_value=None)
    with pytest.raises(MagnitudeError) as exc:
        await client.resolve_model("model-b", auto_load=False)
    assert exc.value.code == "model_not_loaded"


@pytest.mark.asyncio
async def test_resolve_model_auto_loads_when_enabled(respx_mock):
    respx_mock.get("http://127.0.0.1:10100/inference/v1/models").respond(
        200, json={"data": [{"id": "model-a"}]}
    )
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    client._list_cli_models = AsyncMock(return_value=None)
    client.load_model = AsyncMock(return_value={"status": "loaded", "model_id": "model-b"})
    resolved = await client.resolve_model("model-b", auto_load=True)
    assert resolved == "model-b"
    client.load_model.assert_awaited_once_with("model-b")


@pytest.mark.asyncio
async def test_load_model_timeout_raises_typed_error():
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    fake_proc = AsyncMock()
    fake_proc.communicate = AsyncMock(side_effect=[asyncio.TimeoutError(), (b"", b"")])
    fake_proc.kill = lambda: None
    fake_proc.wait = AsyncMock(return_value=None)

    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=fake_proc)):
        with pytest.raises(MagnitudeError) as exc:
            await client.load_model("model-b", timeout=0.01)
    assert exc.value.code == "model_load_timeout"


@pytest.mark.asyncio
async def test_get_status_enriches_with_cli_and_degrades_gracefully(respx_mock):
    respx_mock.get("http://127.0.0.1:10100/inference/v1/models").respond(
        200, json={"data": [{"id": "model-a"}]}
    )
    fake_proc = AsyncMock()
    fake_proc.returncode = 0
    fake_proc.communicate = AsyncMock(
        return_value=(
            json.dumps(
                {
                    "models": [
                        {
                            "id": "model-a",
                            "name": "Model A",
                            "acquisitionState": {"residencyState": {"_tag": "Ready"}},
                        }
                    ]
                }
            ).encode(),
            b"",
        )
    )
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=fake_proc)):
        status = await client.get_status()
    assert status["status"] == "ok"
    assert status["active_models"] == ["model-a"]
    assert status["installed_models"][0]["id"] == "model-a"
    assert status["installed_models"][0]["status"] == "Ready"


@pytest.mark.asyncio
async def test_get_active_models_filters_unloaded_via_cli_residency(respx_mock):
    # Live Magnitude /models returns all installed models, including Unloaded/Stopped.
    respx_mock.get("http://127.0.0.1:10100/inference/v1/models").respond(
        200, json={"data": [{"id": "model-unloaded"}, {"id": "model-ready"}]}
    )
    cli_payload = {
        "models": [
            {
                "modelId": "model-unloaded",
                "presentation": {"displayName": "Unloaded Model"},
                "acquisitionState": {"residencyState": {"_tag": "Unloaded"}},
            },
            {
                "modelId": "model-ready",
                "presentation": {"displayName": "Ready Model"},
                "acquisitionState": {"residencyState": {"_tag": "Ready"}},
            },
        ]
    }
    fake_proc = AsyncMock()
    fake_proc.returncode = 0
    fake_proc.communicate = AsyncMock(return_value=(json.dumps(cli_payload).encode(), b""))

    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=fake_proc)):
        active = await client.get_active_models()
    assert active == ["model-ready"]


def test_remote_base_url_blocked_by_default_unless_allow_remote(monkeypatch):
    monkeypatch.delenv("MAGNITUDE_ALLOW_REMOTE", raising=False)
    with pytest.raises(MagnitudeError) as exc:
        MagnitudeClient(base_url="http://192.168.1.50:10100/inference/v1")
    assert exc.value.code == "remote_host_blocked"

    monkeypatch.setenv("MAGNITUDE_ALLOW_REMOTE", "1")
    allowed = MagnitudeClient(base_url="http://192.168.1.50:10100/inference/v1")
    assert allowed.base_url == "http://192.168.1.50:10100/inference/v1"


@pytest.mark.asyncio
async def test_cli_models_cache_reuses_result_within_ttl_and_invalidates_on_load(respx_mock):
    respx_mock.get("http://127.0.0.1:10100/inference/v1/models").mock(
        return_value=httpx.Response(200, json={"data": [{"id": "m1"}]})
    )
    cli_payload = {
        "models": [
            {
                "modelId": "m1",
                "presentation": {"displayName": "M1"},
                "acquisitionState": {"residencyState": {"_tag": "Ready"}},
            }
        ]
    }
    list_proc = AsyncMock()
    list_proc.returncode = 0
    list_proc.communicate = AsyncMock(return_value=(json.dumps(cli_payload).encode(), b""))
    load_proc = AsyncMock()
    load_proc.returncode = 0
    load_proc.communicate = AsyncMock(return_value=(b"ok", b""))

    spawn = AsyncMock(side_effect=[list_proc, load_proc, list_proc])
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1", cli_cache_ttl=10.0)
    with patch("asyncio.create_subprocess_exec", spawn):
        await client.get_status()
        await client.get_status()
        assert spawn.await_count == 1
        await client.load_model("m1")
        assert spawn.await_count == 3





@pytest.mark.asyncio
async def test_list_models_timeout_reaps_process():
    from unittest.mock import Mock

    client = MagnitudeClient()
    proc = AsyncMock()
    proc.communicate.side_effect = [asyncio.TimeoutError(), (b"", b"")]
    proc.kill = Mock()
    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=proc)):
        assert await client._list_cli_models() is None
    proc.kill.assert_called_once()
    assert proc.communicate.await_count == 2

async def test_remote_catalog_requires_explicit_model_without_using_local_cli(respx_mock, monkeypatch):
    monkeypatch.setenv("MAGNITUDE_ALLOW_REMOTE", "1")
    url = "http://magnitude.example.test/inference/v1"
    respx_mock.get(url + "/models").respond(200, json={"data": [{"id": "remote-model"}]})
    client = MagnitudeClient(base_url=url)
    client._list_cli_models = AsyncMock(return_value=[{"id": "local-model", "status": "Ready"}])
    status = await client.get_status()
    assert status["model_readiness"] == "unknown"
    assert status["default_model"] is None
    assert await client.resolve_model("remote-model", auto_load=False) == "remote-model"
    with pytest.raises(MagnitudeError, match="model_required"):
        await client.resolve_model(None, auto_load=False)
    with pytest.raises(MagnitudeError, match="remote_model_load_unsupported"):
        await client.load_model("remote-model")
    client._list_cli_models.assert_not_awaited()
