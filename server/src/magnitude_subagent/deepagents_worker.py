"""Single-turn, virtual-files-only Deep Agents worker. Run in its isolated environment."""
from __future__ import annotations

import importlib.metadata
import json
import os
import sys
from urllib.parse import urlsplit

ALLOWED_TOOLS = {"ls", "read_file", "write_file"}
MAX_MODEL_CALLS = 4
MAX_TOOL_CALLS = 8
MAX_RESULT_BYTES = 65536
_STAGE = "worker_input"


def run(request):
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

    _STAGE = "dependency_validation"
    sys.addaudithook(guard)
    if importlib.metadata.version("deepagents") != "0.7.47" or importlib.metadata.version("langchain-openai") != "1.8.8":
        raise RuntimeError("Unexpected isolated package versions")
    _STAGE = "dependency_import"
    import httpx
    from deepagents import create_deep_agent
    from deepagents.backends import StateBackend
    from deepagents.backends.utils import create_file_data
    from deepagents.middleware.filesystem import FilesystemMiddleware
    from deepagents.profiles import register_harness_profile, HarnessProfile, GeneralPurposeSubagentProfile
    from langchain.agents.middleware import ModelCallLimitMiddleware, ToolCallLimitMiddleware
    from langchain_core.messages import AIMessage, ToolMessage
    from langchain_openai import ChatOpenAI
    from langgraph.checkpoint.memory import InMemorySaver

    model_name = request["model"]
    expected_url = request["endpoint"].rstrip("/") + "/chat/completions"
    requests = 0

    def request_gate(http_request):
        nonlocal requests
        requests += 1
        if requests > MAX_MODEL_CALLS or http_request.method != "POST" or str(http_request.url) != expected_url:
            raise PermissionError("Unexpected model request")
        body = json.loads(http_request.content)
        if body.get("model") != model_name or body.get("stream"):
            raise PermissionError("Unexpected model or streaming request")
        if any(tool.get("function", {}).get("name") not in ALLOWED_TOOLS for tool in body.get("tools", [])):
            raise PermissionError("Unexpected model tool")

    _STAGE = "model_setup"
    with httpx.Client(trust_env=False, follow_redirects=False, timeout=30, event_hooks={"request": [request_gate]}) as transport:
        model = ChatOpenAI(
            model=model_name, base_url=request["endpoint"], api_key=os.environ.get("LOCAL_MODEL_KEY") or "local-placeholder",
            max_retries=0, timeout=30, max_tokens=1024, use_responses_api=False,
            disable_streaming=True, http_client=transport,
            custom_get_token_ids=lambda text: list(text.encode("utf-8")),
        )
        register_harness_profile("openai", HarnessProfile(
            general_purpose_subagent=GeneralPurposeSubagentProfile(enabled=False),
        ))
        backend = StateBackend()
        graph = create_deep_agent(
            model=model, backend=backend, subagents=[],
            system_prompt="Create a concise implementation plan for the supplied brief. All files are virtual; never claim changes to real files.",
            middleware=[
                FilesystemMiddleware(backend=backend, tools=["ls", "read_file", "write_file"]),
                ModelCallLimitMiddleware(run_limit=MAX_MODEL_CALLS, exit_behavior="error"),
                ToolCallLimitMiddleware(run_limit=MAX_TOOL_CALLS, exit_behavior="error"),
            ],
            checkpointer=InMemorySaver(),
        )
        if set(graph.nodes["tools"].bound._tools_by_name) != ALLOWED_TOOLS:
            raise RuntimeError("Unexpected upstream tool inventory")
        _STAGE = "model_call"
        result = graph.invoke(
            {"messages": [{"role": "user", "content": "Read /brief.txt and produce an implementation plan."}],
             "files": {"/brief.txt": create_file_data(request["prompt"])}},
            {"configurable": {"thread_id": "single-turn"}, "recursion_limit": 24},
        )
    _STAGE = "result_validation"
    messages = result["messages"]
    last = messages[-1]
    if not isinstance(last, AIMessage) or last.tool_calls or not isinstance(last.content, str) or not last.content.strip():
        raise RuntimeError("Incomplete final plan")
    tools = [{"name": msg.name, "args": {}, "status": msg.status} for msg in messages if isinstance(msg, ToolMessage)]
    if not 1 <= requests <= MAX_MODEL_CALLS or len(tools) > MAX_TOOL_CALLS or any(tool["name"] not in ALLOWED_TOOLS for tool in tools):
        raise RuntimeError("Unexpected execution trace")
    return {"text": last.content, "tool_calls": tools, "model_calls": requests}


def main():
    global _STAGE
    _STAGE = "worker_input"
    raw = sys.stdin.buffer.read(32769)
    if len(raw) > 32768:
        raise ValueError("Input too large")
    request = json.loads(raw)
    result = run(request)
    _STAGE = "worker_output"
    raw = json.dumps(result, ensure_ascii=True).encode("utf-8")
    if len(raw) > MAX_RESULT_BYTES:
        raise ValueError("Output too large")
    sys.stdout.buffer.write(raw)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        # Never disclose provider error bodies or user prompts in worker logs.
        sys.stdout.buffer.write(json.dumps({"_worker_error": {"stage": _STAGE, "code": "worker_exception"}}).encode("ascii"))
        raise SystemExit(1) from None
