"""Bounded subprocess lifecycle for fixed, operator-configured workflow workers."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import re

MAX_RESULT_BYTES = 65536
_SAFE_STAGE = re.compile(r"[a-z][a-z0-9_]{0,39}\Z")


class WorkerError(RuntimeError):
    """A bounded worker failure containing no child-process output."""

    def __init__(self, stage: str, code: str = "worker_failed") -> None:
        self.stage = stage if _SAFE_STAGE.fullmatch(stage) else "worker_unknown"
        self.code = code if _SAFE_STAGE.fullmatch(code) else "worker_failed"
        super().__init__(f"{self.stage}:{self.code}")


def _worker_error(data: bytes) -> WorkerError | None:
    if len(data) > 1024:
        return None
    try:
        record = json.loads(data)
    except (ValueError, UnicodeError, RecursionError):
        return None
    if not isinstance(record, dict) or set(record) != {"_worker_error"}:
        return None
    failure = record["_worker_error"]
    if not isinstance(failure, dict) or set(failure) != {"stage", "code"}:
        return None
    stage, code = failure["stage"], failure["code"]
    if not isinstance(stage, str) or not isinstance(code, str):
        return None
    return WorkerError(stage, code)

async def run_worker(python: Path, worker: Path, payload: bytes, home: Path, env: dict[str, str]) -> bytes:
    spawn = asyncio.create_task(asyncio.create_subprocess_exec(
        str(python), "-I", "-X", "utf8", str(worker),
        cwd=home, env=env, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    ))
    process = None
    spawn_failed = False
    try:
        try:
            process = await asyncio.shield(spawn)
        except asyncio.CancelledError:
            raise
        except Exception:
            spawn_failed = True
            raise WorkerError("worker_start", "spawn_failed") from None
        assert process.stdin is not None and process.stdout is not None
        try:
            process.stdin.write(payload)
            await process.stdin.drain()
            process.stdin.close()
        except asyncio.CancelledError:
            raise
        except Exception:
            raise WorkerError("worker_input", "write_failed") from None
        data = bytearray()
        while True:
            chunk = await process.stdout.read(8192)
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > MAX_RESULT_BYTES:
                raise WorkerError("worker_output", "output_limit")
        exit_code = await process.wait()
        if exit_code != 0:
            raise _worker_error(bytes(data)) or WorkerError("worker_exit", "nonzero_exit")
        return bytes(data)
    finally:
        if process is None and not spawn_failed:
            process = await spawn
        if process is not None and process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()
