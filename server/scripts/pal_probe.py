"""Inspect the pinned original PAL MCP server over stdio without inference."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import subprocess
import tempfile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SOURCE_URL = "https://github.com/BeehiveInnovations/pal-mcp-server.git"
SOURCE_COMMIT = "fa78edca0b6bc04ab00ddf5694d855f1b946b87d"
REPORTED_VERSION = "9.8.1"
ALLOWED_TOOLS = frozenset({"chat", "codereview", "listmodels", "version"})
DISABLED_TOOLS = "clink,thinkdeep,planner,consensus,precommit,debug,secaudit,docgen,analyze,refactor,tracer,testgen,challenge,apilookup"
TIMEOUT_SECONDS = 30

_BOOTSTRAP = """
import sys, os, asyncio, json
from pathlib import Path
source = Path(sys.argv[1])
config = json.loads(sys.argv[2])
os.environ.clear()
os.environ.update(config)
if (source / '.env').exists():
    raise RuntimeError('Unexpected PAL dotenv')
async def main():
    def guard(event, args):
        if event.startswith('subprocess.') or event in (
            'os.system', 'os.exec', 'os.spawn', 'os.posix_spawn',
            'socket.connect', 'socket.getaddrinfo', 'socket.gethostbyname',
            'socket.bind', 'socket.sendto',
        ):
            raise PermissionError('Network and subprocess operations disabled in PAL probe')
    sys.addaudithook(guard)
    sys.path.insert(0, str(source))
    import server
    await server.main()
asyncio.run(main())
"""


def _git(source: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-C", str(source), *args], text=True, timeout=10,
        stderr=subprocess.DEVNULL,
    ).strip()


def verify_source(source: Path) -> Path:
    source = source.resolve(strict=True)
    if not (source / "server.py").is_file() or (source / ".env").exists():
        raise ValueError("Expected a dedicated PAL source checkout without .env")
    if _git(source, "remote", "get-url", "origin").lower() != SOURCE_URL.lower():
        raise ValueError("Unexpected PAL origin")
    if _git(source, "rev-parse", "HEAD") != SOURCE_COMMIT:
        raise ValueError("Unexpected PAL commit")
    if _git(source, "status", "--porcelain", "--untracked-files=all"):
        raise ValueError("PAL checkout must be clean")
    return source


def _environment(home: Path) -> dict[str, str]:
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE") if k in os.environ}
    env.update(
        HOME=str(home), USERPROFILE=str(home), TEMP=str(home), TMP=str(home),
        CUSTOM_API_URL="http://127.0.0.1:1/v1", CUSTOM_API_KEY="",
        CUSTOM_MODEL_NAME="offline-fixture", DEFAULT_MODEL="offline-fixture",
        DISABLED_TOOLS=DISABLED_TOOLS, LOG_LEVEL="WARNING",
    )
    return env


async def probe(source: Path, python: Path) -> dict:
    source = verify_source(source)
    python = python.resolve(strict=True)
    if not python.is_file():
        raise ValueError("Expected the dedicated PAL Python interpreter")
    with tempfile.TemporaryDirectory(prefix="pal-probe-home-") as directory:
        home = Path(directory)
        env = _environment(home)
        params = StdioServerParameters(
            command=str(python),
            args=["-I", "-X", "utf8", "-c", _BOOTSTRAP, str(source), json.dumps(env)],
            cwd=home, env=env,
        )
        async with asyncio.timeout(TIMEOUT_SECONDS):
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    init = await session.initialize()
                    tools = (await session.list_tools()).tools
                    names = sorted(t.name for t in tools)
                    if init.server_info.name != "PAL" or init.server_info.version != REPORTED_VERSION:
                        raise ValueError("Unexpected PAL server identity")
                    if names != sorted(ALLOWED_TOOLS):
                        raise ValueError("Unexpected PAL tool inventory")
                    return {
                        "source_commit": SOURCE_COMMIT, "source_tag": "v9.8.2",
                        "reported_version": init.server_info.version,
                        "tools": names, "inference_tested": False,
                    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--python", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(asyncio.run(probe(args.source, args.python))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
