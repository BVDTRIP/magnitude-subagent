"""Opt-in fixed Microsandbox isolation probe; it does not run user work."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import time
import uuid

from magnitude_subagent.agent_runner import AgentRunResult
from magnitude_subagent.workflow_process import WorkerError, run_worker

IMAGE = "docker.io/library/alpine@sha256:4bcff63911fcb4448bd4fdacec207030997caf25e9bea4045fa6c8c44de311d1"
MANIFEST_DIGEST = "sha256:eafc1edb577d2e9b458664a15f23ea1c370214193226069eb22921169fc7e43f"
LAYER_DIGEST = "sha256:418dccb7d85a63a6aa574439840f7a6fa6fd2321b3e2394568a317735e867d35"
VERSION = "0.8.4"
TIMEOUT_SECONDS = 75
MAX_RESULT_BYTES = 4096


def configured_runtime() -> tuple[Path, Path]:
    raw = os.environ.get("MAGNITUDE_MICROSANDBOX_ROOT")
    if not raw:
        raise RuntimeError("microsandbox_unavailable: runtime not configured")
    root = Path(raw).expanduser().resolve()
    python = root / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    marker = root / "fixture-image.txt"
    lock = root / "requirements.lock"
    cache = root / "runtime" / "cache"
    if not python.is_file() or not marker.is_file() or not lock.is_file():
        raise RuntimeError("microsandbox_unavailable: pinned runtime files missing")
    try:
        if marker.read_text(encoding="utf-8").strip() != IMAGE:
            raise ValueError()
        lock_text = lock.read_text(encoding="utf-8").replace("\r\n", "\n")
        if not re.search(r"(?m)^microsandbox==0\.8\.4 \\\\?$", lock_text):
            # Keep the version pin independent from platform-specific wheel hash lines.
            if not re.search(r"(?m)^microsandbox==0\.8\.4\s+\\$", lock_text):
                raise ValueError()
        if not re.search(r"(?m)^microsandbox-core==0\.8\.4 \\\\?$", lock_text):
            if not re.search(r"(?m)^microsandbox-core==0\.8\.4\s+\\$", lock_text):
                raise ValueError()
        manifest_key = hashlib.sha256(IMAGE.encode("utf-8")).hexdigest()
        manifest_file = cache / "manifests" / f"{manifest_key}.json"
        layer_file = cache / "layers" / f"{LAYER_DIGEST.replace(':', '_')}.erofs"
        manifest_text = manifest_file.read_text(encoding="utf-8")
        manifest = json.loads(manifest_text)
        if manifest.get("manifest_digest") != MANIFEST_DIGEST:
            raise ValueError()
        if LAYER_DIGEST not in manifest_text or not layer_file.is_file():
            raise ValueError()
    except (OSError, ValueError, json.JSONDecodeError, RecursionError):
        raise RuntimeError("microsandbox_unavailable: runtime pin or cached image mismatch") from None
    return root, python


async def run_microsandbox_probe(root: Path, python: Path, on_progress=None) -> AgentRunResult:
    """Run two fixed guests with deny-all network policy; check ephemeral isolation."""
    started = time.monotonic()
    stage = "worker_setup"
    try:
        async with asyncio.timeout(TIMEOUT_SECONDS):
            home = root / "runtime"
            env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE") if k in os.environ}
            env.update(HOME=str(root), USERPROFILE=str(root), TMP=str(home / "run"), TEMP=str(home / "run"),
                       MSB_HOME=str(home), MAGNITUDE_MSB_IMAGE=IMAGE,
                       MAGNITUDE_HOST_ONLY_TEST="fixed-host-marker")
            if on_progress:
                on_progress({"phase": "microsandbox_probe", "tool_calls": []})
            stage = "worker_execution"
            raw = await run_worker(python, Path(__file__).with_name("microsandbox_worker.py"), b"{}", home, env)
            stage = "result_validation"
            result = json.loads(raw)
            if len(raw) > MAX_RESULT_BYTES or result != {"status": "ok", "checks": ["guest_linux", "no_host_environment", "scratch_ephemeral", "deny_all_network_policy_configured"]}:
                raise ValueError("Invalid probe result")
    except asyncio.CancelledError:
        raise
    except WorkerError as exc:
        raise RuntimeError(f"microsandbox_failed: stage={exc.stage} code={exc.code}") from None
    except Exception:
        raise RuntimeError(f"microsandbox_failed: stage={stage}") from None
    return AgentRunResult(conversation_id="microsandbox-" + uuid.uuid4().hex, model="fixed-isolation-probe",
                          text="Microsandbox isolation probe passed: two ephemeral Linux guests, no inherited host-only environment, scratch state did not carry over, and deny-all network policy was configured (network enforcement not verified).",
                          elapsed_seconds=time.monotonic() - started)
