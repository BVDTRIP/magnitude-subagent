import json
from typing import Any


def export_transcript(conversation_id: str, turns: list[dict[str, Any]], format: str) -> dict[str, str]:
    messages = [
        {"role": role, "content": turn[key]}
        for turn in turns if isinstance(turn, dict)
        for role, key in (("user", "prompt"), ("assistant", "text"))
        if isinstance(turn.get(key), str)
    ]
    if format == "json":
        return {
            "filename": "magnitude-conversation.json",
            "mime_type": "application/json",
            "content": json.dumps({
                "format": "magnitude-transcript",
                "version": 1,
                "conversation_id": conversation_id,
                "messages": messages,
            }, ensure_ascii=False, indent=2) + "\n",
        }

    parts = ["# Magnitude conversation"]
    for message in messages:
        label = "User" if message["role"] == "user" else "Assistant"
        parts.append(f"## {label}\n\n{message['content']}")
    return {
        "filename": "magnitude-conversation.md",
        "mime_type": "text/markdown",
        "content": "\n\n".join(parts) + "\n",
    }
