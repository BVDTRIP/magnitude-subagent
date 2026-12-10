"""Native Magnitude catalog contracts based on observed CLI and HTTP schemas."""
import json
from unittest.mock import AsyncMock, patch

import pytest

from magnitude_subagent.magnitude_client import MagnitudeClient

BASE = "http://127.0.0.1:10100/inference/v1"


def cli_entry(model_id="m1", status="Ready"):
    return {
        "modelId": model_id,
        "presentation": {"displayName": "Model", "variantLabel": "Q4", "sourceLabel": "Hugging Face"},
        "acquisitionState": {"_tag": "Installed", "residencyState": {"_tag": status},
                             "installation": {"installedBytes": 4000000000}},
        "servingState": {
            "_tag": "Assessed",
            "metadata": {"architecture": "qwen35", "format": "gguf", "maximumContextLength": 262144,
                         "quantization": "Q4_K"},
            "capabilities": {"tools": True, "vision": False, "structuredOutput": True,
                             "reasoning": {"supported": True, "efforts": ["none", "high"]}},
            "assessment": {"_tag": "Fits", "served": {"contextLength": 131072},
                           "memory": {"totalRequiredBytes": 12000000000, "requiredSystemMemoryBytes": 2000000000},
                           "residency": {"_tag": "Resident", "performance": {"_tag": "Estimated",
                               "samples": [{"contextTokens": 25000, "estimatedTokensPerSecond": 40.5}]}}},
        },
    }


def cli_process(entries):
    proc = AsyncMock()
    proc.returncode = 0
    proc.communicate.return_value = (json.dumps({"models": entries}).encode(), b"")
    return proc


@pytest.mark.asyncio
async def test_catalog_distinguishes_reported_context_capabilities_and_estimates(respx_mock):
    respx_mock.get(BASE + "/models").respond(200, json={"data": [
        {"id": "m1", "context_length": 131072, "supported_parameters": ["tools", "reasoning_effort"],
         "top_provider": {"max_completion_tokens": 32768}, "reasoning": {"supported_efforts": ["none", "high"]}},
        {"id": "http-only", "context_length": 8192},
    ]})
    unavailable = {"modelId": "broken", "acquisitionState": {"_tag": "Unavailable"},
                   "servingState": {"_tag": "Failed", "failure": {"code": "model_context_too_small"}}}
    client = MagnitudeClient(base_url=BASE)
    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=cli_process([cli_entry(), unavailable]))):
        status = await client.get_status()
        assert status["active_models"] == ["m1"]
        entries = {item["id"]: item for item in status["installed_models"]}
        profile = entries["m1"]["profile"]
        assert profile["http_listed"] is True
        assert profile["cli"]["maximum_context_tokens"] == 262144
        assert profile["cli"]["served_context_tokens"] == 131072
        assert profile["cli"]["capabilities"] == {"tools": True, "vision": False, "structured_output": True, "reasoning": True}
        assert profile["cli"]["estimated_total_memory_bytes"] == 12000000000
        assert profile["cli"]["estimated_performance"] == [{"context_tokens": 25000, "tokens_per_second": 40.5}]
        assert profile["http"]["context_tokens"] == 131072
        assert profile["http"]["max_completion_tokens"] == 32768
        assert profile["http"]["supported_parameters"] == ["tools", "reasoning_effort"]
        assert entries["broken"]["status"] == "Unavailable"
        assert entries["broken"]["profile"]["cli"]["failure_code"] == "model_context_too_small"
        assert entries["broken"]["profile"]["http_listed"] is False
        assert entries["http-only"]["status"] == "Unknown"
        assert entries["http-only"]["profile"]["http"]["context_tokens"] == 8192
        # A caller cannot mutate the underlying cached CLI metadata.
        profile["cli"]["capabilities"]["tools"] = False
        again = await client.get_status()
        assert again["installed_models"][0]["profile"]["cli"]["capabilities"]["tools"] is True


@pytest.mark.asyncio
async def test_cli_ready_without_exact_http_id_is_not_active(respx_mock):
    respx_mock.get(BASE + "/models").respond(200, json={"data": [{"id": "different", "name": "Model"}]})
    client = MagnitudeClient(base_url=BASE)
    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=cli_process([cli_entry()]))):
        assert await client.get_active_models() == []
        status = await client.get_status()
        assert status["active_models"] == []
        assert status["default_model"] is None
        assert status["installed_models"][0]["profile"]["http_listed"] is False


@pytest.mark.asyncio
async def test_malformed_optional_metadata_is_not_promoted_to_capability(respx_mock):
    entry = cli_entry()
    entry["servingState"]["metadata"]["maximumContextLength"] = True
    entry["servingState"]["capabilities"] = {"tools": "yes", "vision": False}
    entry["servingState"]["assessment"]["served"] = {"contextLength": -1}
    entry["servingState"]["assessment"]["memory"] = {"totalRequiredBytes": "large"}
    entry["servingState"]["assessment"]["residency"]["performance"]["samples"] = [
        {"contextTokens": 100, "estimatedTokensPerSecond": -1}, {"contextTokens": True, "estimatedTokensPerSecond": 5}]
    respx_mock.get(BASE + "/models").respond(200, json={"data": [
        {"id": "m1", "context_length": "131072", "supported_parameters": [1, "tools"],
         "top_provider": {"max_completion_tokens": 0}}]})
    client = MagnitudeClient(base_url=BASE)
    with patch("asyncio.create_subprocess_exec", AsyncMock(return_value=cli_process([entry]))):
        profile = (await client.get_status())["installed_models"][0]["profile"]
    assert "maximum_context_tokens" not in profile["cli"]
    assert "served_context_tokens" not in profile["cli"]
    assert "estimated_total_memory_bytes" not in profile["cli"]
    assert "estimated_performance" not in profile["cli"]
    assert profile["cli"]["capabilities"] == {"vision": False}
    assert "context_tokens" not in profile["http"]
    assert "max_completion_tokens" not in profile["http"]
    assert "supported_parameters" not in profile["http"]
