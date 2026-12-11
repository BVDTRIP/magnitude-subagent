"""Run only the pinned, fixed Microsandbox isolation fixture."""
from __future__ import annotations

import asyncio
from importlib.metadata import version
import json
import os
from uuid import uuid4

from microsandbox import Network, Sandbox


CHECK_ENV = 'test -z "${MAGNITUDE_HOST_ONLY_TEST+x}"; test "$(uname -s)" = Linux'
FIRST = CHECK_ENV + '; printf marker >/tmp/magnitude-isolation-fixture; test "$(cat /tmp/magnitude-isolation-fixture)" = marker; echo MSB_FIRST'
SECOND = CHECK_ENV + '; test ! -e /tmp/magnitude-isolation-fixture; echo MSB_SECOND'


async def _run_case(script: str, marker: str) -> None:
    async with await Sandbox.create(
        "magnitude-fixture-" + uuid4().hex,
        image=os.environ["MAGNITUDE_MSB_IMAGE"], cpus=1, memory=256,
        network=Network.none(),
    ) as sandbox:
        result = await sandbox.exec("/bin/sh", ["-ec", script], timeout=15)
        if result.exit_code != 0 or result.stdout_text.strip() != marker:
            raise RuntimeError("guest check failed")


async def main() -> None:
    if version("microsandbox") != "0.8.4" or version("microsandbox-core") != "0.8.4":
        raise RuntimeError("runtime version mismatch")
    if os.environ.get("MAGNITUDE_HOST_ONLY_TEST") != "fixed-host-marker":
        raise RuntimeError("host marker missing")
    async with asyncio.timeout(45):
        await _run_case(FIRST, "MSB_FIRST")
        await _run_case(SECOND, "MSB_SECOND")
    print(json.dumps({"status": "ok", "checks": [
        "guest_linux", "no_host_environment", "scratch_ephemeral", "deny_all_network_policy_configured",
    ]}))


if __name__ == "__main__":
    asyncio.run(main())
