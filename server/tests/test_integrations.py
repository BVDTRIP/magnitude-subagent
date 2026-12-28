from pathlib import Path
import tomllib
from unittest.mock import AsyncMock

from magnitude_subagent import integrations
from magnitude_subagent.agent_runner import SessionStore
from magnitude_subagent.main import create_server
from magnitude_subagent.magnitude_client import MagnitudeClient


def test_inventory_distinguishes_presence_from_health(monkeypatch):
    for key in ("PAL", "DEEPAGENTS", "MCP_AGENT", "MICROSANDBOX"):
        monkeypatch.delenv(f"MAGNITUDE_{key}_ROOT", raising=False)
    monkeypatch.delenv("MAGNITUDE_CODEMODE_URL", raising=False)
    monkeypatch.delenv("MAGNITUDE_ALLOW_REMOTE", raising=False)
    monkeypatch.setattr(integrations, "_installed", lambda name: None)
    monkeypatch.setattr(integrations.rtk_filter, "supported_platform", lambda: False)
    items = {item["id"]: item for item in integrations.integration_inventory()}
    assert len(items) == 13
    assert items["guidance"]["state"] == items["rtk"]["state"] == "unavailable"
    assert items["pydantic-ai"]["state"] == "unavailable"
    assert items["microsandbox"]["state"] == "blocked"
    assert items["bfcl"]["state"] == "offline_only"
    assert all(items[name]["state"] == "unavailable" for name in ("pal", "deepagents", "mcp-agent"))
    assert items["codemode"]["version"] == "local"
    assert items["codemode"]["state"] == "unavailable"
    assert "not live health" in items["codemode"]["limit"].lower()
    assert items["capability-wiki"]["version"] == "local"
    assert items["capability-wiki"]["state"] == "offline_only"
    assert "no live health" in items["capability-wiki"]["limit"].lower()
    assert items["rizzo-flow"]["version"] == "local"
    assert items["rizzo-flow"]["state"] == "offline_only"
    assert "fails open" in items["rizzo-flow"]["limit"].lower()


def test_codemode_inventory_validates_loopback_url(monkeypatch):
    monkeypatch.delenv("MAGNITUDE_ALLOW_REMOTE", raising=False)
    monkeypatch.setenv("MAGNITUDE_CODEMODE_URL", "http://127.0.0.1:4319")
    items = {item["id"]: item for item in integrations.integration_inventory()}
    assert items["codemode"]["state"] == "present"

    monkeypatch.setenv("MAGNITUDE_CODEMODE_URL", "http://example.com:4319")
    items = {item["id"]: item for item in integrations.integration_inventory()}
    assert items["codemode"]["state"] == "blocked"

    monkeypatch.setenv("MAGNITUDE_CODEMODE_URL", "not-a-url")
    items = {item["id"]: item for item in integrations.integration_inventory()}
    assert items["codemode"]["state"] == "blocked"


def test_inventory_does_not_accept_wrong_version(monkeypatch):
    versions = {"json-repair": "0.64.10", "guidance": "0.3.1", "llguidance": "1.0.0"}
    monkeypatch.setattr(integrations, "_installed", versions.get)
    monkeypatch.setattr(integrations.rtk_filter, "supported_platform", lambda: False)
    items = {item["id"]: item for item in integrations.integration_inventory()}
    assert items["json-repair"]["state"] == "present"
    assert items["guidance"]["state"] == "unavailable"


async def test_inventory_mcp_does_not_contact_model(tmp_path):
    client = MagnitudeClient()
    client.get_status = AsyncMock(side_effect=AssertionError("no model access"))
    client.resolve_model = AsyncMock(side_effect=AssertionError("no model access"))
    runner = AsyncMock(side_effect=AssertionError("no agent"))
    server = create_server(magnitude_client=client, session_store=SessionStore(tmp_path), runner=runner)
    tool = next(t for t in await server.list_tools() if t.name == "magnitude_ui_integrations")
    assert tool.meta["ui"]["visibility"] == ["app"]
    await server.call_tool(tool.name, {})
    client.get_status.assert_not_awaited()
    client.resolve_model.assert_not_awaited()
    runner.assert_not_awaited()

def test_managed_inventory_does_not_claim_verified_versions(monkeypatch, tmp_path):
    for adapter in (integrations.pal_adapter, integrations.deepagents_adapter, integrations.mcp_agent_workflows):
        monkeypatch.setattr(adapter, "configured_runtime", lambda: tmp_path)
    items = {item["id"]: item for item in integrations.integration_inventory()}
    for name in ("pal", "deepagents", "mcp-agent"):
        assert items[name]["state"] == "present"
        assert items[name]["installed_versions"] == {}
        assert "presence only" in items[name]["limit"]


def test_pydantic_ai_inventory_matches_pyproject_pin():
    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    planner_deps = data["project"]["optional-dependencies"]["planner"]
    pinned = next(d for d in planner_deps if d.startswith("pydantic-ai-slim"))
    expected_version = pinned.split("==", 1)[1]

    items = {item["id"]: item for item in integrations.integration_inventory()}
    assert items["pydantic-ai"]["version"] == expected_version
