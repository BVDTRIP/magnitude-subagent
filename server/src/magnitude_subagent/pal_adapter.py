"""Explicit, single-turn PAL sidecar using a configured local provider only."""
from __future__ import annotations

import asyncio
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
import uuid
import zipfile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from magnitude_subagent.agent_runner import AgentRunRequest, AgentRunResult
from magnitude_subagent.magnitude_client import MagnitudeClient, MagnitudeError

PAL_COMMIT = "fa78edca0b6bc04ab00ddf5694d855f1b946b87d"
PAL_ORIGIN = "https://github.com/BeehiveInnovations/pal-mcp-server.git"
PAL_VERSION = "9.8.1"  # upstream tag v9.8.2 reports 9.8.1
PAL_TOOLS = {"chat", "listmodels", "version"}
DISABLED_TOOLS = "clink,thinkdeep,planner,consensus,codereview,precommit,debug,secaudit,docgen,analyze,refactor,tracer,testgen,challenge,apilookup"
TIMEOUT_SECONDS = 120
MAX_PROMPT_BYTES = 8192
MAX_RESPONSE_BYTES = 65536
MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
PINNED_GGUF_MODEL = "hf:unsloth/Qwen3.5-4B-MTP-GGUF/Qwen3.5-4B-UD-Q4_K_XL.gguf"
PINNED_GGUF_MODEL_ALIAS = "magnitude-qwen35-4b-mtp-ud-q4-k-xl"
SAFE_FAILURE_REASONS = {
    "pal_invalid_response", "pal_response_limit", "pal_upstream_failed",
    "pal_response_identity_mismatch", "pal_empty_response", "pal_tool_error",
}

# The isolated source copy cannot load the operator's .env or modify their checkout.
# The hook is a Python-level restriction, not an OS/native-code sandbox.
BOOTSTRAP = """
import asyncio, json, os, sys
from pathlib import Path
source = Path(sys.argv[1])
config = json.loads(sys.argv[2])
key = os.environ.get("CUSTOM_API_KEY", "")
os.environ.clear()
os.environ.update(config)
os.environ["CUSTOM_API_KEY"] = key
if (source / ".env").exists():
    raise RuntimeError("Unexpected dotenv")
async def main():
    from urllib.parse import urlsplit
    address = urlsplit(config["CUSTOM_API_URL"])
    def guard(event, args):
        if event == "socket.connect":
            target = args[1]
            if not isinstance(target, tuple) or target[:2] != ("127.0.0.1", address.port):
                raise PermissionError("Non-local endpoint blocked")
        if event in ("socket.getaddrinfo", "socket.gethostbyname"):
            if args[0] != "127.0.0.1":
                raise PermissionError("Name resolution blocked")
        if event.startswith("subprocess.") or event in (
            "socket.bind", "socket.sendto", "os.system", "os.exec", "os.spawn", "os.posix_spawn",
        ):
            raise PermissionError("Sidecar operation blocked")
    sys.addaudithook(guard)
    sys.path.insert(0, str(source))
    import server
    await server.main()
asyncio.run(main())
"""


def validate_request(client: MagnitudeClient, prompt: str) -> str:
    if not isinstance(prompt, str) or not prompt.strip():
        raise MagnitudeError("invalid_request", "PAL requires nonblank inline text.")
    try:
        if len(prompt.encode("utf-8")) > MAX_PROMPT_BYTES:
            raise ValueError()
    except (UnicodeError, ValueError):
        raise MagnitudeError("invalid_request", "PAL prompt exceeds the UTF-8 input limit.") from None
    endpoint = client.validate_text_endpoint()
    parsed = urlsplit(endpoint)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or not parsed.port:
        raise MagnitudeError("pal_endpoint_blocked", "PAL requires a literal IPv4 loopback HTTP endpoint with explicit port.")
    return endpoint


def configured_runtime() -> tuple[Path, Path]:
    root = os.environ.get("MAGNITUDE_PAL_ROOT")
    if not root:
        raise MagnitudeError("pal_unavailable", "Set MAGNITUDE_PAL_ROOT to a dedicated pinned PAL checkout and environment.")
    root_path = Path(root).expanduser().resolve()
    src = root_path / "src"
    python = root_path / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not (src / "server.py").is_file() or not python.is_file():
        raise MagnitudeError("pal_unavailable", "Configured PAL source or interpreter is missing.")
    return src, python


async def _snapshot(source: Path, destination: Path) -> None:
    def git(*args):
        return subprocess.check_output(
            ["git", "-C", str(source), *args], stderr=subprocess.DEVNULL, timeout=10,
        )
    def copy():
        if git("remote", "get-url", "origin").decode().strip().lower() != PAL_ORIGIN.lower():
            raise ValueError("PAL origin mismatch")
        if git("rev-parse", "HEAD").decode().strip() != PAL_COMMIT:
            raise ValueError("PAL commit mismatch")
        if git("status", "--porcelain", "--untracked-files=all").strip():
            raise ValueError("PAL source is modified")
        data = git("archive", "--format=zip", PAL_COMMIT)
        if len(data) > MAX_ARCHIVE_BYTES:
            raise ValueError("PAL source exceeds archive limit")
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist()) > MAX_ARCHIVE_BYTES:
                raise ValueError("PAL source exceeds extraction limit")
            for item in archive.infolist():
                path = Path(item.filename)
                if path.is_absolute() or ".." in path.parts or any(":" in part for part in path.parts):
                    raise ValueError("Invalid archive member")
                if (item.external_attr >> 16) & 0o170000 == 0o120000:
                    raise ValueError("Linked archive member")
            archive.extractall(destination)
        if (destination / ".env").exists():
            raise ValueError("Unexpected dotenv")
    # Keep cancellation from cleaning the temporary directory while the worker is writing.
    task = asyncio.create_task(asyncio.to_thread(copy))
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise


def _environment(home: Path, endpoint: str, model: str, key: str | None) -> dict[str, str]:
    if model != PINNED_GGUF_MODEL and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./-]{0,255}", model):
        raise MagnitudeError("pal_model_unsupported", "PAL pilot requires an unambiguous model ID without option suffixes.")
    registry = home / "models.json"
    entry = {
        "model_name": model, "friendly_name": model, "context_window": 8192,
        "max_output_tokens": 1024, "supports_function_calling": False,
        "supports_images": False, "supports_json_mode": False,
        "supports_extended_thinking": False, "allow_code_generation": False,
    }
    if model == PINNED_GGUF_MODEL:
        # PAL parses every colon as its model:option syntax before resolving
        # models, so use a colon-free registry alias at its MCP boundary.
        entry["aliases"] = [PINNED_GGUF_MODEL_ALIAS]
    registry.write_text(json.dumps({"models": [entry]}), encoding="utf-8")
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE") if k in os.environ}
    env.update(HOME=str(home), USERPROFILE=str(home), TMP=str(home), TEMP=str(home),
               CUSTOM_API_URL=endpoint, CUSTOM_API_KEY=key or "",
               CUSTOM_MODEL_NAME=model, DEFAULT_MODEL=model,
               CUSTOM_MODELS_CONFIG_PATH=str(registry), DISABLED_TOOLS=DISABLED_TOOLS,
               LOG_LEVEL="CRITICAL")
    return env


def _response(result, expected_model: str) -> str:
    if result.is_error:
        raise RuntimeError("pal_tool_error")
    if len(result.content) != 1 or result.content[0].type != "text":
        raise RuntimeError("pal_invalid_response")
    raw = result.content[0].text
    if len(raw.encode("utf-8")) > MAX_RESPONSE_BYTES:
        raise RuntimeError("pal_response_limit")
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError):
        raise RuntimeError("pal_invalid_response") from None
    if not isinstance(body, dict) or body.get("status") not in {"success", "continuation_available"}:
        raise RuntimeError("pal_upstream_failed")
    metadata = body.get("metadata")
    if not isinstance(metadata, dict) or metadata.get("provider_used") != "custom" or metadata.get("model_used") != expected_model or metadata.get("tool_name") != "chat":
        raise RuntimeError("pal_response_identity_mismatch")
    content = body.get("content")
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("pal_empty_response")
    return content


async def run_pal_chat(req: AgentRunRequest, client: MagnitudeClient, source: Path, python: Path, on_progress=None) -> AgentRunResult:
    started = time.monotonic()
    endpoint = validate_request(client, req.prompt)
    stage = "temporary_workspace"
    try:
        async with asyncio.timeout(TIMEOUT_SECONDS):
            with tempfile.TemporaryDirectory(prefix="magnitude-pal-") as directory:
                home = Path(directory)
                staged = home / "source"
                if on_progress:
                    on_progress({"phase": "pal_starting", "tool_calls": []})
                stage = "source_snapshot"
                await _snapshot(source, staged)
                stage = "runtime_setup"
                env = _environment(home, endpoint, req.model, client.api_key)
                safe_config = {k: v for k, v in env.items() if k != "CUSTOM_API_KEY"}
                stage = "server_start"
                params = StdioServerParameters(
                    command=str(python), args=["-I", "-X", "utf8", "-c", BOOTSTRAP, str(staged), json.dumps(safe_config)],
                    cwd=home, env=env,
                )
                # Do not forward upstream logs into MCP or expose raw exception details.
                with open(os.devnull, "w", encoding="utf-8") as errlog:
                    async with stdio_client(params, errlog=errlog) as (read, write):
                        async with ClientSession(read, write) as session:
                            stage = "session_initialize"
                            init = await session.initialize()
                            stage = "tool_discovery"
                            names = {t.name for t in (await session.list_tools()).tools}
                            stage = "server_contract"
                            if init.server_info.name != "PAL" or init.server_info.version != PAL_VERSION or names != PAL_TOOLS:
                                raise RuntimeError("pal_contract_mismatch")
                            if on_progress:
                                on_progress({"phase": "pal_chat", "tool_calls": []})
                            stage = "provider_call"
                            pal_model = PINNED_GGUF_MODEL_ALIAS if req.model == PINNED_GGUF_MODEL else req.model
                            result = await session.call_tool("chat", {
                                "prompt": req.prompt, "model": pal_model, "absolute_file_paths": [],
                                "images": [], "working_directory_absolute_path": str(home),
                            })
                            stage = "response_validation"
                            content = _response(result, pal_model)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        reason = str(exc) if isinstance(exc, RuntimeError) and stage == "response_validation" else ""
        suffix = f" reason={reason}" if reason in SAFE_FAILURE_REASONS else ""
        raise RuntimeError(f"pal_failed: stage={stage}{suffix}") from None
    return AgentRunResult(conversation_id="pal-" + uuid.uuid4().hex, model=req.model,
                          text=content, elapsed_seconds=time.monotonic() - started)
