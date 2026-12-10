"""Managed MCP Agent review bridge; no independent task registry."""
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


def validate_request(client: MagnitudeClient, prompt: str) -> str:
    try:
        if not prompt.strip() or len(prompt.encode("utf-8")) > 8192:
            raise ValueError()
    except (UnicodeError, ValueError):
        raise MagnitudeError("invalid_request", "MCP Agent requires nonblank inline text up to 8192 UTF-8 bytes.") from None
    endpoint = client.validate_text_endpoint()
    parsed = urlsplit(endpoint)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or not parsed.port:
        raise MagnitudeError("mcp_agent_endpoint_blocked", "MCP Agent requires literal IPv4 loopback HTTP with explicit port.")
    return endpoint


def configured_runtime() -> Path:
    root = os.environ.get("MAGNITUDE_MCP_AGENT_ROOT")
    if not root:
        raise MagnitudeError("mcp_agent_unavailable", "Set MAGNITUDE_MCP_AGENT_ROOT to the dedicated pinned environment.")
    python = Path(root).expanduser().resolve() / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        raise MagnitudeError("mcp_agent_unavailable", "Configured MCP Agent interpreter is missing.")
    return python


async def run_review(req: AgentRunRequest, client: MagnitudeClient, python: Path, on_progress=None) -> AgentRunResult:
    started = time.monotonic()
    endpoint = validate_request(client, req.prompt)
    stage = "runtime_setup"
    try:
        async with asyncio.timeout(TIMEOUT_SECONDS):
            with tempfile.TemporaryDirectory(prefix="magnitude-mcp-agent-") as directory:
                home = Path(directory)
                env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE") if k in os.environ}
                env.update(HOME=str(home), USERPROFILE=str(home), TMP=str(home), TEMP=str(home),
                           OTEL_SDK_DISABLED="true", LOCAL_MODEL_KEY=client.api_key or "")
                payload = json.dumps({"endpoint": endpoint, "model": req.model, "prompt": req.prompt}).encode()
                if on_progress:
                    on_progress({"phase": "mcp_agent_review", "tool_calls": []})
                stage = "worker_execution"
                raw = await run_worker(python, Path(__file__).with_name("mcp_agent_worker.py"), payload, home, env)
                stage = "result_validation"
                result = json.loads(raw)
                text = result["text"]
                if not isinstance(text, str) or not text.strip() or result["tool_calls"] != [] or result["model_calls"] != 4:
                    raise ValueError("Invalid review result")
    except asyncio.CancelledError:
        raise
    except WorkerError as exc:
        raise RuntimeError(f"mcp_agent_failed: stage={exc.stage} code={exc.code}") from None
    except Exception:
        raise RuntimeError(f"mcp_agent_failed: stage={stage}") from None
    return AgentRunResult(conversation_id="mcp-agent-" + uuid.uuid4().hex, model=req.model, text=text,
                          elapsed_seconds=time.monotonic()-started)
