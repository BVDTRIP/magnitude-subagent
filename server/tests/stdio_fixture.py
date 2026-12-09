"""Subprocess entry point for exercising MCP with local, deterministic dependencies."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from magnitude_subagent.agent_runner import AgentRunRequest, AgentRunResult, SessionStore
from magnitude_subagent.magnitude_client import MagnitudeClient
from magnitude_subagent.main import create_server
from magnitude_subagent.task_manager import TaskManager

MODEL = "fixture-model"
CONVERSATION = "d50c753a-a182-4adb-ac94-c3290b942747"
BASE_URL = "http://127.0.0.1:10100/inference/v1"


class FixtureClient(MagnitudeClient):
    async def get_status(self):
        return {"status": "ok", "active_models": [MODEL], "default_model": MODEL}

    async def get_active_models(self):
        return [MODEL]

    async def load_model(self, model_id):
        raise AssertionError(f"Unexpected model load: {model_id}")


def run(root: Path) -> None:
    store = SessionStore(root / "sessions")

    async def runner(request: AgentRunRequest) -> AgentRunResult:
        assert not request.allow_shell and not request.allow_web
        continuing = request.conversation_id is not None
        stage = "follow-up" if continuing else "initial"
        gate = root / f"{stage}.ready"
        async with asyncio.timeout(30):
            while not gate.is_file():
                await asyncio.sleep(0.01)

        if continuing:
            assert request.conversation_id == CONVERSATION
            assert store.load_metadata(CONVERSATION)["model"] == request.model
        else:
            store.save_metadata(
                CONVERSATION,
                {"model": request.model, "mode": request.mode, "workspace": request.workspace},
            )

        return AgentRunResult(
            conversation_id=CONVERSATION,
            model=request.model,
            text=f"{stage}: {request.prompt}",
        )

    server = create_server(
        magnitude_client=FixtureClient(base_url=BASE_URL),
        task_manager=TaskManager(max_concurrent=1),
        session_store=store,
        runner=runner,
    )
    server.run(transport="stdio")


if __name__ == "__main__":
    run(Path(sys.argv[1]))
