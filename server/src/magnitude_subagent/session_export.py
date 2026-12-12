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

def parse_transcript(content: str) -> list[dict[str, str]]:
    if len(content) > 2_000_000:
        raise ValueError("Transcript exceeds the 2,000,000-character import limit.")
    try:
        bundle = json.loads(content)
    except (ValueError, RecursionError) as exc:
        raise ValueError("Transcript must be valid JSON.") from exc
    if (
        not isinstance(bundle, dict)
        or bundle.get("format") != "magnitude-transcript"
        or type(bundle.get("version")) is not int
        or bundle["version"] != 1
        or not isinstance(bundle.get("messages"), list)
    ):
        raise ValueError("Expected a Magnitude transcript v1 export.")
    messages = bundle["messages"]
    if not 1 <= len(messages) <= 4000:
        raise ValueError("A transcript must contain between 1 and 4,000 messages.")

    turns: list[dict[str, str]] = []
    for message in messages:
        if not isinstance(message, dict) or message.get("role") not in ("user", "assistant"):
            raise ValueError("Each message must be from the user or assistant.")
        text = message.get("content")
        if not isinstance(text, str):
            raise ValueError("Every message must contain text.")
        try:
            text.encode("utf-8")
        except UnicodeError as exc:
            raise ValueError("Message text contains invalid Unicode.") from exc
        if message["role"] == "user":
            turns.append({"prompt": text})
        elif turns and "prompt" in turns[-1] and "text" not in turns[-1]:
            turns[-1]["text"] = text
        else:
            turns.append({"text": text})
    return turns
