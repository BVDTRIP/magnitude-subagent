"""Single-run MCP Agent review workflow with serialized local provider requests."""
from __future__ import annotations

import asyncio
import importlib.metadata
import json
import os
import sys
from urllib.parse import urlsplit

MAX_RESULT_BYTES = 65536
QWEN35_4B_GGUF = "hf:unsloth/Qwen3.5-4B-MTP-GGUF/Qwen3.5-4B-UD-Q4_K_XL.gguf"
STAGES = ("security", "api", "tests", "synthesis")
_STAGE = "worker_input"


class ProviderResultError(RuntimeError):
    """Fixed diagnostic codes for an unusable provider completion."""


async def run(request):
    global _STAGE
    _STAGE = "endpoint_validation"
    endpoint = urlsplit(request["endpoint"])
    if endpoint.scheme != "http" or endpoint.hostname != "127.0.0.1" or not endpoint.port or endpoint.username or endpoint.query or endpoint.fragment:
        raise ValueError("Invalid local endpoint")

    def guard(event, args):
        if event == "socket.connect":
            target = args[1]
            if not isinstance(target, tuple) or target[:2] != ("127.0.0.1", endpoint.port):
                raise PermissionError("Non-local endpoint blocked")
        if event in ("socket.getaddrinfo", "socket.gethostbyname") and args[0] != "127.0.0.1":
            raise PermissionError("Name resolution blocked")
        if event.startswith("subprocess.") or event in ("socket.bind", "socket.sendto", "os.system", "os.exec", "os.spawn", "os.posix_spawn"):
            raise PermissionError("Worker operation blocked")

    # The Windows event loop's self-pipe exists before the hook is installed.
    _STAGE = "dependency_validation"
    sys.addaudithook(guard)
    if importlib.metadata.version("mcp-agent") != "0.2.6" or importlib.metadata.version("mcp") != "1.30.0" or importlib.metadata.version("openai") != "3.66.0":
        raise RuntimeError("Unexpected isolated package versions")
    _STAGE = "dependency_import"
    from mcp_agent.app import MCPApp
    from mcp_agent.agents.agent import AgentTasks, InitAggregatorRequest
    from mcp_agent.config import Settings
    from mcp_agent.executor.executor import AsyncioExecutor
    from mcp_agent.workflows.factory import AgentSpec, create_parallel_llm
    from mcp_agent.workflows.llm.augmented_llm import RequestParams
    from mcp_agent.workflows.llm.augmented_llm_openai import OpenAICompletionTasks, RequestCompletionRequest

    model = request["model"]
    lock = asyncio.Lock()

    class LocalSerialExecutor(AsyncioExecutor):
        def __init__(self):
            super().__init__()
            self.completed = 0

        async def execute(self, task, *args, **kwargs):
            method = getattr(task, "__func__", None)
            if method is AgentTasks.initialize_aggregator_task:
                init = InitAggregatorRequest.model_validate(args[0])
                if init.agent_name not in STAGES or init.server_names:
                    raise RuntimeError("Unexpected agent configuration")
                result = await super().execute(task, *args, **kwargs)
                if isinstance(result, BaseException):
                    raise result
                return result
            if method is AgentTasks.shutdown_aggregator_task:
                if args[0] not in STAGES:
                    raise RuntimeError("Unexpected agent shutdown")
                result = await super().execute(task, *args, **kwargs)
                if isinstance(result, BaseException):
                    raise result
                return result
            if task is not OpenAICompletionTasks.request_completion_task:
                raise RuntimeError("Unexpected workflow activity")
            completion = RequestCompletionRequest.model_validate(args[0])
            if completion.config.base_url != request["endpoint"] or completion.payload.get("model") != model or completion.payload.get("tools"):
                raise RuntimeError("Unexpected provider configuration")
            if model == QWEN35_4B_GGUF:
                # The upstream OpenAI factory omits this value for non-OpenAI model IDs.
                completion = completion.model_copy(update={"payload": {
                    **completion.payload, "reasoning_effort": "none",
                }})
                args = (completion, *args[1:])
            async with lock:
                if self.completed >= len(STAGES):
                    raise RuntimeError("Workflow activity limit")
                result = await super().execute(task, *args, **kwargs)
                if isinstance(result, BaseException):
                    raise result
                if not result.choices:
                    raise ProviderResultError("no_choices")
                choice = result.choices[0]
                if choice.finish_reason == "length":
                    raise ProviderResultError("completion_token_limit")
                if choice.finish_reason != "stop" or choice.message.tool_calls:
                    raise ProviderResultError("unexpected_completion")
                if not choice.message.content:
                    raise ProviderResultError("empty_completion")
                self.completed += 1
                return result

        async def execute_many(self, tasks, *args, **kwargs):
            results = await super().execute_many(tasks, *args, **kwargs)
            for result in results:
                if isinstance(result, BaseException):
                    raise result
            return results

    _STAGE = "workflow_setup"
    settings = Settings(
        _env_file=None, execution_engine="asyncio",
        usage_telemetry={"enabled": False}, otel={"enabled": False},
        agents={"enabled": False}, mcp={"servers": {}},
        logger={"transports": ["none"], "type": "none"},
        openai={"base_url": request["endpoint"], "api_key": os.environ.get("LOCAL_MODEL_KEY") or "local-placeholder", "default_model": model, "reasoning_effort": "none"},
    )
    async with MCPApp(name="magnitude-local-review", settings=settings).run() as app:
        context = app.context
        executor = LocalSerialExecutor()
        context.executor = executor
        params = RequestParams(
            model=model, maxTokens=768 if model == QWEN35_4B_GGUF else 512,
            max_iterations=1, use_history=False, parallel_tool_calls=False,
        )
        specs = [
            AgentSpec(name="security", instruction="Review the supplied text for security defects. Return findings and evidence in at most 60 words.", server_names=[]),
            AgentSpec(name="api", instruction="Review API contracts, correctness and compatibility in the supplied text. Return findings and evidence in at most 60 words.", server_names=[]),
            AgentSpec(name="tests", instruction="Review the supplied text for test coverage and failure paths. Return findings and evidence in at most 60 words.", server_names=[]),
        ]
        # The factory treats the first colon as a provider separator.
        workflow = create_parallel_llm(
            fan_out=specs,
            fan_in=AgentSpec(name="synthesis", instruction="Synthesize the three reviews into prioritized findings. Use at most 100 words. Do not invent evidence or modify files.", server_names=[]),
            provider="openai", model=f"openai:{model}", request_params=params, context=context,
            name="local-review",
        )
        _STAGE = "model_workflow"
        text = await workflow.generate_str(request["prompt"], request_params=params)
        _STAGE = "result_validation"
        if executor.completed != len(STAGES) or not isinstance(text, str) or not text.strip():
            raise RuntimeError("Incomplete review workflow")
    return {"text": text, "tool_calls": [], "model_calls": executor.completed}


def main():
    global _STAGE
    _STAGE = "worker_input"
    raw = sys.stdin.buffer.read(32769)
    if len(raw) > 32768:
        raise ValueError("Input too large")
    request = json.loads(raw)
    result = asyncio.run(run(request))
    _STAGE = "worker_output"
    data = json.dumps(result, ensure_ascii=True).encode("utf-8")
    if len(data) > MAX_RESULT_BYTES:
        raise ValueError("Output too large")
    sys.stdout.buffer.write(data)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        code = str(exc) if isinstance(exc, ProviderResultError) else "worker_exception"
        sys.stdout.buffer.write(json.dumps({"_worker_error": {"stage": _STAGE, "code": code}}).encode("ascii"))
        raise SystemExit(1) from None
