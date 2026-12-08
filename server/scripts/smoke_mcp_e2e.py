"""Live end-to-end MCP stdio smoke test against running Magnitude server."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


SERVER_DIR = Path(__file__).resolve().parent.parent
PLUGIN_DIR = SERVER_DIR.parent


async def main() -> int:
    params = StdioServerParameters(
        command="uv",
        args=[
            "--directory",
            str(SERVER_DIR),
            "run",
            "--no-sync",
            "magnitude-subagent",
        ],
        env={
            "MAGNITUDE_BASE_URL": "http://127.0.0.1:10100/inference/v1",
            "MAGNITUDE_MAX_CONCURRENT_TASKS": "1",
        },
    )

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            tool_names = sorted(t.name for t in tools.tools)
            print("[smoke] Tools:", tool_names, file=sys.stderr)
            assert len(tool_names) == 6

            status_res = await session.call_tool("magnitude_status", {})
            status_data = json.loads(status_res.content[0].text)
            print("[smoke] magnitude_status:", json.dumps(status_data)[:300], file=sys.stderr)
            assert status_data["status"] == "ok"

            inv_res = await session.call_tool(
                "magnitude_invoke_subagent",
                {
                    "prompt": "List the top-level files in this workspace using list_directory and summarize what this plugin does in 2 sentences.",
                    "workspace": str(PLUGIN_DIR),
                    "mode": "readonly",
                    "wait_seconds": 30,
                },
            )
            inv_data = json.loads(inv_res.content[0].text)
            while inv_data.get("status") == "running":
                print("[smoke] Still running, polling...", file=sys.stderr)
                poll_res = await session.call_tool(
                    "magnitude_task_status",
                    {"task_id": inv_data["task_id"], "wait_seconds": 30},
                )
                inv_data = json.loads(poll_res.content[0].text)

            print("[smoke] invoke result:", json.dumps(inv_data, indent=2)[:800], file=sys.stderr)
            assert inv_data["status"] == "completed", inv_data
            conv_id = inv_data["conversation_id"]
            assert conv_id

            msg_res = await session.call_tool(
                "magnitude_send_message",
                {
                    "conversation_id": conv_id,
                    "message": "Which exact filename in this plugin defines the MCP server configuration?",
                    "wait_seconds": 30,
                },
            )
            msg_data = json.loads(msg_res.content[0].text)
            while msg_data.get("status") == "running":
                poll_res = await session.call_tool(
                    "magnitude_task_status",
                    {"task_id": msg_data["task_id"], "wait_seconds": 30},
                )
                msg_data = json.loads(poll_res.content[0].text)

            print("[smoke] follow-up result:", json.dumps(msg_data, indent=2)[:800], file=sys.stderr)
            assert msg_data["status"] == "completed", msg_data
            assert "mcp_config.json" in msg_data["text"].lower(), msg_data["text"]
            print("[smoke] ALL LIVE E2E CHECKS PASSED!", file=sys.stderr)
            return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
