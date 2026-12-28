"""Script-aware token estimation and turn-level context compaction."""

from __future__ import annotations

import math
import re
import unicodedata
from typing import Any


def _char_token_weight(ch: str) -> float:
    cp = ord(ch)
    if (
        (0x4E00 <= cp <= 0x9FFF)
        or (0x3400 <= cp <= 0x4DBF)
        or (0x20000 <= cp <= 0x2EBFF)
        or (0xF900 <= cp <= 0xFAFF)
        or (0x3040 <= cp <= 0x309F)
        or (0x30A0 <= cp <= 0x30FF)
        or (0xAC00 <= cp <= 0xD7AF)
        or (0x1100 <= cp <= 0x11FF)
        or (0x3100 <= cp <= 0x312F)
    ):
        return 0.8
    if (
        (0x1F000 <= cp <= 0x1FAFF)
        or (0x2600 <= cp <= 0x27BF)
        or (0xFE00 <= cp <= 0xFE0F)
        or unicodedata.category(ch) == "So"
    ):
        return 1.5
    return 0.25


def estimate_tokens(text: str) -> int:
    """Estimate token count using script-aware character weights."""
    if not text:
        return 0
    total = sum(_char_token_weight(ch) for ch in text)
    return max(1, math.ceil(total))


def _collapse(text: Any, limit: int = 160) -> str:
    if not isinstance(text, str):
        return ""
    cleaned = re.sub(r"\s+", " ", text).strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: max(0, limit - 3)] + "..." if limit >= 4 else cleaned[:limit]


def _extract_tool_names(turn: dict[str, Any]) -> list[str]:
    raw_calls = turn.get("tool_calls")
    if not isinstance(raw_calls, list):
        return []
    names: list[str] = []
    seen: set[str] = set()
    for call in raw_calls:
        if not isinstance(call, dict):
            continue
        name = call.get("name") or call.get("tool") or call.get("tool_name")
        if isinstance(name, str):
            trimmed = name.strip()
            if trimmed and trimmed not in seen:
                seen.add(trimmed)
                names.append(trimmed)
    return names


def _turn_text_for_tokens(turn: dict[str, Any]) -> str:
    parts: list[str] = []
    prompt = turn.get("prompt")
    text = turn.get("text")
    if isinstance(prompt, str) and prompt:
        parts.append(prompt)
    if isinstance(text, str) and text:
        parts.append(text)
    tool_names = _extract_tool_names(turn)
    if tool_names:
        parts.append(" ".join(tool_names))
    return "\n".join(parts)


def _summarize_turn(turn: dict[str, Any]) -> str:
    user_part = _collapse(turn.get("prompt"), 140)
    assistant_part = _collapse(turn.get("text"), 140)
    segments = [
        f"User: {user_part or '(empty)'}",
        f"Assistant: {assistant_part or '(empty)'}",
    ]
    tool_names = _extract_tool_names(turn)
    if tool_names:
        segments.append(f"Tools: {', '.join(tool_names)}")
    return " / ".join(segments)


def compact_turns(
    turns: list[dict[str, Any]],
    *,
    keep_recent: int = 4,
    max_chars: int = 8000,
) -> dict[str, Any]:
    """Summarize older turns while preserving the most recent `keep_recent` turns intact."""
    if not turns:
        return {
            "summary": "",
            "kept_turns": [],
            "compacted_count": 0,
            "estimated_tokens_before": 0,
            "estimated_tokens_after": 0,
        }

    tokens_before = sum(estimate_tokens(_turn_text_for_tokens(t)) for t in turns)
    keep = max(0, int(keep_recent))
    limit = max(0, int(max_chars))

    if keep == 0:
        older = turns
        kept: list[dict[str, Any]] = []
    else:
        older = turns[:-keep]
        kept = list(turns[-keep:])

    if not older or limit == 0:
        summary = ""
    else:
        lines = [_summarize_turn(turn) for turn in older]
        joined = "\n".join(lines)
        if len(joined) > limit:
            summary = (joined[: limit - 3] + "...") if limit >= 4 else joined[:limit]
        else:
            summary = joined

    tokens_after = estimate_tokens(summary) + sum(
        estimate_tokens(_turn_text_for_tokens(t)) for t in kept
    )

    return {
        "summary": summary,
        "kept_turns": kept,
        "compacted_count": len(older),
        "estimated_tokens_before": tokens_before,
        "estimated_tokens_after": tokens_after,
    }
