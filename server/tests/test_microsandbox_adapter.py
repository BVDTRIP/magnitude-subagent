from unittest.mock import AsyncMock

import pytest

from magnitude_subagent import microsandbox_adapter, integrations
from magnitude_subagent.agent_runner import SessionStore
from magnitude_subagent.main import create_server
from magnitude_subagent.magnitude_client import MagnitudeClient
from test_mcp_server import _extract_payload


async def test_probe_unconfigured_does_not_contact_model(tmp_path, monkeypatch):
    monkeypatch.delenv("MAGNITUDE_MICROSANDBOX_ROOT", raising=False)
    client = MagnitudeClient()
    client.resolve_model = AsyncMock(side_effect=AssertionError("no discovery"))
    server = create_server(magnitude_client=client, session_store=SessionStore(tmp_path))
    result = _extract_payload(await server.call_tool("magnitude_microsandbox_probe", {}))
    assert result["error"] == "microsandbox_unavailable"
    client.resolve_model.assert_not_awaited()


async def test_probe_reports_only_verified_worker_result(tmp_path, monkeypatch):
    root, python = tmp_path, tmp_path / "python"
    monkeypatch.setattr(microsandbox_adapter, "configured_runtime", lambda: (root, python))
    worker = AsyncMock(return_value=b'{"status":"ok","checks":["guest_linux","no_host_environment","scratch_ephemeral","deny_all_network_policy_configured"]}')
    monkeypatch.setattr(microsandbox_adapter, "run_worker", worker)
    client = MagnitudeClient()
    client.resolve_model = AsyncMock(side_effect=AssertionError("no discovery"))
    server = create_server(magnitude_client=client, session_store=SessionStore(tmp_path))
    result = _extract_payload(await server.call_tool("magnitude_microsandbox_probe", {}))
    assert result["status"] == "completed"
    assert result["model"] == "fixed-isolation-probe"
    assert result["sandbox_active"] is False
    assert "network enforcement not verified" in result["text"]
    assert worker.await_args.args[1].name == "microsandbox_worker.py"
    assert worker.await_args.args[2] == b"{}"
    client.resolve_model.assert_not_awaited()


async def test_probe_rejects_missing_check(tmp_path, monkeypatch):
    monkeypatch.setattr(microsandbox_adapter, "run_worker", AsyncMock(return_value=b'{"status":"ok","checks":[]}'))
    with pytest.raises(RuntimeError, match="result_validation"):
        await microsandbox_adapter.run_microsandbox_probe(tmp_path, tmp_path / "python")


def test_inventory_configured_probe_is_not_live_health(tmp_path, monkeypatch):
    monkeypatch.setattr(microsandbox_adapter, "configured_runtime", lambda: (tmp_path, tmp_path / "python"))
    item = next(i for i in integrations.integration_inventory() if i["id"] == "microsandbox")
    assert item["state"] == "present"
    assert item["installed_versions"] == {}
    assert "probe" in item["scope"].lower()
    assert "not" in item["limit"].lower()
