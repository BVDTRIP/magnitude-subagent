"""Antigravity PreInvocation hook: activates Magnitude Subagent delegation on `/magnitude-subagent`."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path


TRIGGER_RE = re.compile(r"(?:^|\s)/magnitude-subagent(?:\b|$)", re.IGNORECASE)


def _load_skill_text() -> str:
    skill_path = Path(__file__).resolve().parent.parent / "skills" / "magnitude-subagent" / "SKILL.md"
    if skill_path.is_file():
        return skill_path.read_text(encoding="utf-8").strip()
    return ""


def main() -> int:
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except ValueError:
        sys.stdout.write("{}")
        return 0

    last_input = str(payload.get("lastUserInput") or "")
    invocation_num = payload.get("invocationNum")

    # Fire only when the user explicitly invoked `/magnitude-subagent` and on the first model invocation of the turn.
    if not TRIGGER_RE.search(last_input):
        sys.stdout.write("{}")
        return 0

    if isinstance(invocation_num, int) and invocation_num > 1:
        sys.stdout.write("{}")
        return 0

    workspace_paths = payload.get("workspacePaths") or []
    cwd = payload.get("cwd") or (workspace_paths[0] if workspace_paths else "")
    ws_hint = f"\nActive workspace path: `{cwd}`" if cwd else ""
    skill_text = _load_skill_text()

    system_msg = (
        "<EXTREMELY_IMPORTANT>\n"
        "The user explicitly triggered `/magnitude-subagent`.\n"
        "You MUST delegate the requested task to the local Magnitude subagent via the `magnitude-subagent_maglocal` MCP tools "
        "(`magnitude_invoke_subagent`, `magnitude_send_message`, `magnitude_task_status`, `magnitude_status`, `magnitude_open_chat`) "
        "instead of performing the work yourself with cloud models."
        f"{ws_hint}\n\n"
        "Follow these exact instructions:\n\n"
        f"{skill_text}\n"
        "</EXTREMELY_IMPORTANT>"
    )

    out = {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": system_msg,
                }
            }
        ],
        "terminationBehavior": "",
    }
    sys.stdout.write(json.dumps(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
