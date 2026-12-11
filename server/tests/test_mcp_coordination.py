"""Exercise allowlist resolution and sequential calls over a real MCP subprocess."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from magnitude_subagent.config_loader import load_allowlisted_mcp_servers


async def test_allowlisted_stdio_server_coordinates_two_tools(tmp_path, monkeypatch):
    config = tmp_path / "mcp.json"
    fixture = tmp_path / "magnitude-subagent" / "mcp_coordination_fixture.py"
    fixture.parent.mkdir()
    fixture.write_bytes(Path(__file__).with_name(fixture.name).read_bytes())
    config.write_text(json.dumps({"mcpServers": {
        "coordination": {
            "command": sys.executable,
            "args": [str(fixture)],
            "env": {"FIXTURE_TICKET": "ticket-3fd2", "FIXTURE_RECEIPT": "receipt-8ae4"},
        },
        "recursive-module": {"command": sys.executable, "args": ["-m", "magnitude_subagent.main"]},
        "recursive-entrypoint": {"command": "C:/venv/Scripts/magnitude-subagent.exe"},
    }}), encoding="utf-8")
    monkeypatch.setenv("MAGNITUDE_HARNESS", "generic")
    monkeypatch.setenv("MAGNITUDE_MCP_CONFIG_PATHS", str(config))
    with pytest.raises(ValueError, match="Unknown MCP server"):
        load_allowlisted_mcp_servers(["not-listed"])

    [server] = load_allowlisted_mcp_servers(["recursive-module", "coordination", "recursive-entrypoint"])
    params = StdioServerParameters(command=server.command, args=server.args, env=server.env)
    async with asyncio.timeout(30), stdio_client(params) as (read, write):
        async with ClientSession(read, write, read_timeout_seconds=10) as client:
            await client.initialize()
            tools = await client.list_tools()
            assert {tool.name for tool in tools.tools} == {"issue_ticket", "redeem_ticket"}

            premature = await client.call_tool("redeem_ticket", {"ticket_value": "ticket-3fd2"})
            assert premature.is_error
            issued = await client.call_tool("issue_ticket", {})
            assert not issued.is_error
            assert issued.structured_content == {"result": "ticket-3fd2"}
            redeemed = await client.call_tool(
                "redeem_ticket", {"ticket_value": issued.structured_content["result"]}
            )
            assert not redeemed.is_error
            assert redeemed.structured_content == {"result": "receipt-8ae4"}
