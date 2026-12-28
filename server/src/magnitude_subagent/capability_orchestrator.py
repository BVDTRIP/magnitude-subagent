"""Fail-open pre-turn capability orchestrator and compact brief formatter."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from magnitude_subagent.codemode_client import CodemodeClient, CodemodeError

_LOGGER = logging.getLogger(__name__)

_GREETING_PROMPTS = frozenset(
    {
        "ok",
        "okay",
        "k",
        "yes",
        "no",
        "si",
        "sì",
        "ciao",
        "hi",
        "hey",
        "hello",
        "grazie",
        "thanks",
        "thank you",
        "ok grazie",
        "va bene",
        "perfetto",
        "bene",
        "top",
        "cool",
        "great",
        "done",
        "danke",
        "hallo",
    }
)

_TECHNICAL_MARKER_RE = re.compile(
    r"[/\\._`#]|(?:\b(?:fix|build|test|run|git|mcp|tauri|rust|ts|js|py|bug|file|edit|plan|review|video|audio|rea|skill)\b)"
)


def is_trivial_prompt(user_message: str) -> bool:
    """Return True for short conversational/greeting turns that do not need orchestration."""
    if not isinstance(user_message, str):
        return True
    trimmed = re.sub(r"[!?.,;:]+$", "", user_message.strip().lower()).strip()
    if not trimmed:
        return True
    if trimmed in _GREETING_PROMPTS:
        return True
    return len(trimmed) < 12 and _TECHNICAL_MARKER_RE.search(trimmed) is None


def _resolve_strategy(result: dict[str, Any]) -> str:
    raw_strategy = str(result.get("strategy") or "").strip().lower()
    if result.get("shouldPlanFirst") or raw_strategy in ("workflow", "plan_first"):
        return "plan_first"
    if result.get("shouldDelegate") or raw_strategy == "delegate":
        return "delegate"
    if raw_strategy == "discover_more":
        return "discover_more"
    return "direct"


def _format_mandate_line(mandate: Any) -> str | None:
    if not isinstance(mandate, dict):
        return None
    mandate_id = str(mandate.get("id") or "").strip()
    router_tool = str(mandate.get("routerTool") or "").strip()
    rule = str(mandate.get("rule") or "").strip()
    header = f"{mandate_id} (router: {router_tool})" if mandate_id and router_tool else mandate_id
    if header and rule:
        return f"mandate: {header} — {rule}"
    if header:
        return f"mandate: {header}"
    if rule:
        return f"mandate: {rule}"
    return None


def format_capability_brief(result: dict[str, Any]) -> str:
    """Format a Codemode `/orchestrate` payload into a compact `<capability_brief>` block."""
    if not result or not isinstance(result, dict) or result.get("skipped"):
        return ""

    lines: list[str] = [f"strategy: {_resolve_strategy(result)}"]

    primary_domain = result.get("primaryDomain")
    if isinstance(primary_domain, str) and primary_domain.strip():
        lines.append(f"domain: {primary_domain.strip()}")

    mandate_line = _format_mandate_line(result.get("ecosystemMandate"))
    if mandate_line:
        lines.append(mandate_line)

    raw_skills = result.get("selectedSkills")
    if not isinstance(raw_skills, list):
        raw_skills = result.get("skills")
    if isinstance(raw_skills, list):
        skill_items: list[str] = []
        for item in raw_skills[:3]:
            if isinstance(item, dict):
                name = str(item.get("name") or "").strip()
                cid = str(item.get("canonicalId") or item.get("id") or "").strip()
                if name and cid and name != cid:
                    skill_items.append(f"{name} ({cid})")
                elif name or cid:
                    skill_items.append(name or cid)
            elif isinstance(item, str) and item.strip():
                skill_items.append(item.strip())
        if skill_items:
            lines.append(
                f"skills: {', '.join(skill_items)} — load via capability-wiki__read_skill or view_file"
            )

    raw_tools = None
    for key in ("selectedMcpTools", "mcpTools", "mcp_tools", "tools"):
        candidate = result.get(key)
        if isinstance(candidate, list):
            raw_tools = candidate
            break
    if isinstance(raw_tools, list):
        tool_items: list[str] = []
        for item in raw_tools[:5]:
            if isinstance(item, dict):
                cid = str(item.get("canonicalId") or item.get("id") or item.get("codeCall") or "").strip()
                if cid:
                    tool_items.append(cid)
            elif isinstance(item, str) and item.strip():
                tool_items.append(item.strip())
        if tool_items:
            lines.append(
                f"mcp_tools: {', '.join(tool_items)} — inspect with get_capability_details before execute"
            )

    return "<capability_brief>\n" + "\n".join(lines) + "\n</capability_brief>"


async def orchestrate_agent_turn(
    user_message: str,
    *,
    mode: str,
    workspace: str | None = None,
    client: CodemodeClient | None = None,
    enabled: bool = True,
    timeout: float = 2.2,
) -> tuple[str, dict[str, Any] | None]:
    """Query Codemode `/orchestrate` before an agent turn, failing open on errors or timeouts."""
    if not enabled or is_trivial_prompt(user_message):
        return "", None

    payload: dict[str, Any] = {
        "task": user_message,
        "surface": "code" if mode == "coding" else "agent",
        "workspaceHints": {"hasSourceRepo": True} if workspace else None,
        "maxSkills": 3,
        "maxTools": 5,
    }
    try:
        resolved_client = client if client is not None else CodemodeClient()
        result = await asyncio.wait_for(
            resolved_client.orchestrate(payload, timeout=timeout),
            timeout=timeout,
        )
    except (TimeoutError, CodemodeError, OSError, ValueError) as exc:
        if isinstance(exc, CodemodeError) and exc.code == "remote_endpoint_forbidden":
            _LOGGER.warning("Capability orchestration skipped: %s", exc)
        else:
            _LOGGER.debug("Capability orchestration failed open: %s", exc)
        return "", None

    if not isinstance(result, dict):
        return "", None
    return format_capability_brief(result), result
