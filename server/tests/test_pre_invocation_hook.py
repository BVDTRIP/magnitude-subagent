"""Exercise the actual Antigravity PreInvocation process protocol."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

_HOOK = Path(__file__).resolve().parents[2] / "hooks" / "pre_invocation.py"


def _invoke_hook(stdin: str) -> dict:
    process = subprocess.run(
        [sys.executable, str(_HOOK)],
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=10,
        check=True,
    )
    assert process.stderr == ""
    return json.loads(process.stdout)


@pytest.mark.parametrize(
    "stdin",
    [
        "",
        "{broken-json",
        '{"lastUserInput": "Status of magnitude-subagent", "invocationNum": 1}',
        '{"lastUserInput": "/magnitude-subagent run task", "invocationNum": 2}',
    ],
)
def test_hook_noops_for_invalid_or_non_triggering_input(stdin: str) -> None:
    assert _invoke_hook(stdin) == {}


@pytest.mark.parametrize("cwd_provided", [True, False])
def test_hook_injects_delegation_on_first_invocation(cwd_provided: bool) -> None:
    payload = {
        "lastUserInput": "/magnitude-subagent run task",
        "invocationNum": 1,
        "workspacePaths": ["/fallback/workspace"],
    }
    workspace = "/fallback/workspace"
    if cwd_provided:
        workspace = "/active/workspace"
        payload["cwd"] = workspace

    result = _invoke_hook(json.dumps(payload))

    assert result["terminationBehavior"] == ""
    assert len(result["injectSteps"]) == 1
    message = result["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert f"Active workspace path: `{workspace}`" in message
    assert "magnitude-subagent_maglocal" in message
    assert "magnitude_invoke_subagent" in message
