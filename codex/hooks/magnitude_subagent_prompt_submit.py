#!/usr/bin/env python3
"""Codex UserPromptSubmit hook: activates Magnitude Subagent delegation on `/magnitude-subagent` or `$magnitude-subagent`."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path


TRIGGER_RE = re.compile(r"(?:^|\s)[/$]magnitude-subagent(?:\b|$)", re.IGNORECASE)


def _load_skill_text() -> str:
    skill_path = Path.home() / ".codex" / "skills" / "magnitude-subagent" / "SKILL.md"
    if skill_path.is_file():
        return skill_path.read_text(encoding="utf-8").strip()
    return ""


def main() -> int:
    try:
        raw = sys.stdin.buffer.read(1024 * 1024)
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            return 0

        prompt = payload.get("prompt", "")
        if not isinstance(prompt, str) or not TRIGGER_RE.search(prompt):
            return 0

        cwd = str(payload.get("cwd") or "").strip()
        ws_hint = f"\nActive workspace path: `{cwd}`" if cwd else ""
        skill_text = _load_skill_text()

        context = (
            "The user explicitly triggered `/magnitude-subagent`.\n"
            "Delegate the requested task to the local Magnitude subagent via the `maglocal` MCP server tools "
            "(`magnitude_invoke_subagent`, `magnitude_send_message`, `magnitude_task_status`, `magnitude_status`, `magnitude_open_chat`) "
            "instead of executing the work directly with cloud models."
            f"{ws_hint}\n\n"
            "Follow these exact instructions:\n\n"
            f"{skill_text}"
        )

        result = {
            "hookSpecificOutput": {
                "hookEventName": "UserPromptSubmit",
                "additionalContext": context,
            }
        }
        sys.stdout.write(json.dumps(result, ensure_ascii=False))
    except (OSError, UnicodeDecodeError, ValueError):
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
