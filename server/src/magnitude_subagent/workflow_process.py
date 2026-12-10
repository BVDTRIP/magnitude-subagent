"""Bounded subprocess lifecycle for fixed, operator-configured workflow workers."""
from __future__ import annotations

import asyncio
from pathlib import Path

MAX_RESULT_BYTES = 65536

async def run_worker(python: Path, worker: Path, payload: bytes, home: Path, env: dict[str, str]) -> bytes:
    spawn = asyncio.create_task(asyncio.create_subprocess_exec(
        str(python), "-I", "-X", "utf8", str(worker),
        cwd=home, env=env, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    ))
    process = None
    try:
        process = await asyncio.shield(spawn)
        assert process.stdin is not None and process.stdout is not None
        process.stdin.write(payload)
        await process.stdin.drain()
        process.stdin.close()
        data = bytearray()
        while True:
            chunk = await process.stdout.read(8192)
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > MAX_RESULT_BYTES:
                raise RuntimeError("Worker output limit exceeded")
        if await process.wait() != 0:
            raise RuntimeError("Worker failed")
        return bytes(data)
    finally:
        if process is None:
            process = await spawn
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()
