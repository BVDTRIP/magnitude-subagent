"""Run bounded offline component probes in the respective hash-locked environments."""
from __future__ import annotations

import argparse
import importlib.metadata
import json
import sys


def _offline_guard(event, args):
    if event.startswith("subprocess.") or event in (
        "socket.connect", "socket.getaddrinfo", "socket.gethostbyname",
        "socket.bind", "socket.sendto", "os.system", "os.exec", "os.spawn",
        "os.posix_spawn",
    ):
        raise PermissionError("Network and subprocess disabled in offline probe")


def deepagents_probe():
    sys.addaudithook(_offline_guard)
    from deepagents.backends import StateBackend
    from deepagents.middleware.filesystem import FilesystemState
    from langgraph.graph import StateGraph, START, END
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.types import interrupt, Command

    class State(FilesystemState):
        text: str
        observed: str

    def stage(state):
        result = StateBackend().write("/context.txt", state["text"])
        if result.error is not None:
            raise RuntimeError("Virtual context write failed")
        return {}

    def pause(state):
        interrupt("checkpoint")
        return {}

    def read(state):
        items = StateBackend().download_files(["/context.txt", "/outside.txt"])
        if items[0].error is not None or items[1].error is None:
            raise RuntimeError("Virtual context boundary failed")
        return {"observed": items[0].content.decode("utf-8")}

    graph = StateGraph(State)
    for name, node in (("stage", stage), ("pause", pause), ("read", read)):
        graph.add_node(name, node)
    graph.add_edge(START, "stage")
    graph.add_edge("stage", "pause")
    graph.add_edge("pause", "read")
    graph.add_edge("read", END)
    compiled = graph.compile(checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": "fixture-1"}}
    compiled.invoke({"text": "fixture: alpha"}, config)
    if compiled.get_state(config).next != ("pause",):
        raise RuntimeError("Expected paused checkpoint")
    result = compiled.invoke(Command(resume=True), config)
    if result["observed"] != "fixture: alpha":
        raise RuntimeError("Checkpoint resume did not preserve content")
    if compiled.get_state({"configurable": {"thread_id": "fixture-2"}}).values:
        raise RuntimeError("Virtual data leaked across threads")
    return {"checkpoint_resume": True, "thread_isolation": True, "inference_tested": False}


async def mcp_agent_probe():
    # Windows asyncio creates its own local self-pipe before installing the guard.
    sys.addaudithook(_offline_guard)
    from datetime import timedelta
    from mcp_agent.app import MCPApp
    from mcp_agent.config import Settings
    from mcp_agent.executor.executor import AsyncioExecutor, ExecutorConfig
    from mcp_agent.workflows.parallel.fan_out import FanOut

    settings = Settings(
        _env_file=None, usage_telemetry={"enabled": False}, otel={"enabled": False},
        agents={"enabled": False}, logger={"transports": ["none"], "type": "none"},
        mcp={"servers": {}}, execution_engine="asyncio",
    )
    async with MCPApp(name="offline-fixture", settings=settings).run() as app:
        context = app.context
        context.executor = AsyncioExecutor(config=ExecutorConfig(
            max_concurrent_activities=1, timeout_seconds=timedelta(seconds=5),
        ))

        def count(text):
            return len(text)

        def words(text):
            return len(text.split())

        result = await FanOut(functions=[count, words], context=context).generate_str("hello world")
        if result != {"count": "11", "words": "2"}:
            raise RuntimeError("Unexpected upstream fan-out result")
    return {"function_fanout": True, "result": result, "inference_tested": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("component", choices=["deepagents", "mcp-agent"])
    args = parser.parse_args()
    expected = {"deepagents": "0.7.47", "mcp-agent": "0.2.6"}[args.component]
    version = importlib.metadata.version(args.component)
    if version != expected:
        raise RuntimeError("Unexpected upstream package version")
    if args.component == "deepagents":
        result = deepagents_probe()
    else:
        import asyncio
        result = asyncio.run(mcp_agent_probe())
    print(json.dumps({"component": args.component, "version": version, **result}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
