"""Opt-in Deep Agents plan through TaskManager, without SDK delegation."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import tempfile
import time
from urllib.parse import urlsplit
import uuid

from magnitude_subagent.agent_runner import AgentRunRequest, AgentRunResult
from magnitude_subagent.magnitude_client import MagnitudeClient, MagnitudeError
from magnitude_subagent.workflow_process import WorkerError, run_worker

TIMEOUT_SECONDS = 120
TOOLS = {"ls", "read_file", "write_file"}


def validate_request(client: MagnitudeClient, prompt: str) -> str:
    try:
        if not prompt.strip() or len(prompt.encode("utf-8")) > 8192:
            raise ValueError()
    except (UnicodeError, ValueError):
        raise MagnitudeError("invalid_request", "Deep Agents requires nonblank inline text up to 8192 UTF-8 bytes.") from None
    endpoint = client.validate_text_endpoint()
    parsed = urlsplit(endpoint)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or not parsed.port:
        raise MagnitudeError("deepagents_endpoint_blocked", "Deep Agents requires a literal IPv4 loopback HTTP endpoint with explicit port.")
    return endpoint


def configured_runtime() -> Path:
    root = os.environ.get("MAGNITUDE_DEEPAGENTS_ROOT")
    if not root:
        raise MagnitudeError("deepagents_unavailable", "Set MAGNITUDE_DEEPAGENTS_ROOT to the dedicated pinned environment.")
    python = Path(root).expanduser().resolve() / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        raise MagnitudeError("deepagents_unavailable", "Configured Deep Agents interpreter is missing.")
    return python




async def run_deepagents_plan(req: AgentRunRequest, client: MagnitudeClient, python: Path, on_progress=None) -> AgentRunResult:
    started = time.monotonic()
    endpoint = validate_request(client, req.prompt)
    stage = "runtime_setup"
    try:
        async with asyncio.timeout(TIMEOUT_SECONDS):
            with tempfile.TemporaryDirectory(prefix="magnitude-deepagents-") as directory:
                home = Path(directory)
                env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE") if k in os.environ}
                env.update(HOME=str(home), USERPROFILE=str(home), TMP=str(home), TEMP=str(home),
                           LANGSMITH_TRACING="false", LANGCHAIN_TRACING_V2="false",
                           OTEL_SDK_DISABLED="true", LOCAL_MODEL_KEY=client.api_key or "")
                payload = json.dumps({"endpoint": endpoint, "model": req.model, "prompt": req.prompt}).encode()
                if on_progress:
                    on_progress({"phase": "deepagents_planning", "tool_calls": []})
                stage = "worker_execution"
                raw = await run_worker(python, Path(__file__).with_name("deepagents_worker.py"), payload, home, env)
                stage = "result_validation"
                result = json.loads(raw)
                text = result["text"]
                calls = result["tool_calls"]
                if not isinstance(text, str) or not text.strip() or not isinstance(calls, list) or len(calls) > 8:
                    raise ValueError("Invalid worker result")
                if any(not isinstance(call, dict) or call.get("name") not in TOOLS for call in calls):
                    raise ValueError("Invalid worker trace")
    except asyncio.CancelledError:
        raise
    except WorkerError as exc:
        raise RuntimeError(f"deepagents_failed: stage={exc.stage} code={exc.code}") from None
    except Exception:
        raise RuntimeError(f"deepagents_failed: stage={stage}") from None
    return AgentRunResult(conversation_id="deepagents-" + uuid.uuid4().hex, model=req.model, text=text,
                          tool_calls=calls, elapsed_seconds=time.monotonic()-started)
