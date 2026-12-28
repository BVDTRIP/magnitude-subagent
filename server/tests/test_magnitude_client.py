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


@pytest.mark.asyncio
async def test_http_catalog_blocks_redirects(respx_mock):
    redirect_route = respx_mock.get("http://127.0.0.1:10100/inference/v1/models").respond(
        302, headers={"Location": "http://169.254.169.254/latest/meta-data/"}
    )
    target_route = respx_mock.get("http://169.254.169.254/latest/meta-data/").respond(
        200, json={"data": [{"id": "hijacked"}]}
    )
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")

    async with client._make_http_client(1.0) as http_client:
        assert http_client.follow_redirects is False
        assert http_client.trust_env is False

    with pytest.raises(MagnitudeError) as exc:
        await client._get_http_catalog()
    assert exc.value.code == "magnitude_unreachable"
    assert redirect_route.call_count == 1
    assert target_route.call_count == 0


def test_validate_text_endpoint_respects_no_proxy(monkeypatch):
    for var in ("http_proxy", "https_proxy", "all_proxy", "ALL_PROXY", "no_proxy"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HTTP_PROXY", "http://proxy:8080")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")

    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1")
    assert client.validate_text_endpoint() == "http://127.0.0.1:10100/inference/v1"


def test_supports_summary_constraint_localhost_alias():
    from magnitude_subagent.magnitude_client import QWEN35_4B_GGUF

    assert MagnitudeClient(base_url="http://localhost:10100/inference/v1").supports_summary_constraint(QWEN35_4B_GGUF) is True
    assert MagnitudeClient(base_url="http://[::1]:10100/inference/v1").supports_summary_constraint(QWEN35_4B_GGUF) is True
    assert MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1").supports_summary_constraint(QWEN35_4B_GGUF) is True
    assert MagnitudeClient(base_url="http://localhost:10101/inference/v1").supports_summary_constraint(QWEN35_4B_GGUF) is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "first_outcome",
    [
        httpx.ConnectError("transient connect failure"),
        httpx.Response(503, json={"error": "loading"}),
    ],
)
async def test_get_http_catalog_retries_once_on_connect_error_or_503(respx_mock, monkeypatch, first_outcome):
    url = "http://127.0.0.1:10100/inference/v1"
    effects = [
        first_outcome,
        httpx.Response(200, json={"data": [{"id": "model-ready"}]}),
    ]
    route = respx_mock.get(f"{url}/models").mock(side_effect=effects)
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)

    client = MagnitudeClient(base_url=url)
    catalog = await client._get_http_catalog()
    assert catalog == {"model-ready": {"id": "model-ready"}}
    assert route.call_count == 2
    assert sleeps == [0.25]


@pytest.mark.asyncio
async def test_complete_text_does_not_retry_on_503_or_connect_error(respx_mock):
    url = "http://127.0.0.1:10100/inference/v1"
    route = respx_mock.post(f"{url}/chat/completions").respond(503, json={"error": "busy"})
    client = MagnitudeClient(base_url=url)
    with pytest.raises(httpx.HTTPStatusError):
        await client.complete_text("m1", "hi", "sys")
    assert route.call_count == 1

