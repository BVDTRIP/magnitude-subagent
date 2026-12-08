"""Phase 0 Go/No-Go compatibility spike: google-antigravity LocalOpenAIAgentConfig + Magnitude."""

from __future__ import annotations

import asyncio
import os
import sys

import httpx
from google.antigravity import Agent, LocalOpenAIAgentConfig


BASE_URL = os.environ.get("MAGNITUDE_BASE_URL", "http://127.0.0.1:10100/inference/v1")


async def main() -> int:
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(f"{BASE_URL}/models")
        resp.raise_for_status()
        models = [m["id"] for m in resp.json().get("data", [])]

    if not models:
        print("ERROR: No active models loaded in Magnitude.", file=sys.stderr)
        return 1

    active_model = models[0]
    print(f"[spike] Using active Magnitude model: {active_model}", file=sys.stderr)

    workspace = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
    config = LocalOpenAIAgentConfig(
        model=active_model,
        base_url=BASE_URL,
        workspaces=[workspace],
    ).lightweight()

    tool_calls: list[str] = []
    async with Agent(config=config) as agent:
        response = await agent.chat(
            "Use list_directory on the workspace root and reply with the exact list of top-level entries."
        )
        async for call in response.tool_calls:
            tool_calls.append(f"{call.name}({call.args})")
            print(f"[spike] Tool call: {call.name}({call.args})", file=sys.stderr)
        text = await response.text()

    print(f"[spike] Total tool calls: {len(tool_calls)}", file=sys.stderr)
    print(f"[spike] Final response:\n{text}", file=sys.stderr)
    if not tool_calls:
        print("WARNING: Model replied without invoking any tool.", file=sys.stderr)
    return 0 if text.strip() else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
