import hashlib
import json
from typing import Any


def _messages(turns: list[dict[str, Any]]) -> list[dict[str, str]]:
    return [
        {"role": role, "content": turn[key]}
        for turn in turns if isinstance(turn, dict)
        for role, key in (("user", "prompt"), ("assistant", "text"))
        if isinstance(turn.get(key), str)
    ]


def export_transcript(conversation_id: str, turns: list[dict[str, Any]], format: str) -> dict[str, str]:
    messages = _messages(turns)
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

MAX_IMPORT_CHARS = 2_000_000


def export_bundle(
    conversations: list[tuple[str, str | None, list[dict[str, Any]]]],
) -> dict[str, str]:
    items = []
    for conversation_id, title, turns in conversations:
        messages = _messages(turns)
        if not 1 <= len(messages) <= 4000:
            raise ValueError(f"Conversation {conversation_id} must have 1–4,000 text messages.")
        items.append({"id": conversation_id, "title": title or "", "messages": messages})
    content = json.dumps({
        "format": "magnitude-transcript-bundle", "version": 1, "conversations": items,
    }, ensure_ascii=False, indent=2) + "\n"
    if len(content) > MAX_IMPORT_CHARS:
        raise ValueError("Bundle exceeds the import limit. Export fewer conversations at once.")
    return {"filename": "magnitude-conversations.json", "mime_type": "application/json", "content": content}


def parse_transcripts(content: str) -> list[tuple[str | None, list[dict[str, str]]]]:
    if len(content) > MAX_IMPORT_CHARS:
        raise ValueError("Transcript exceeds the 2,000,000-character import limit.")
    try:
        bundle = json.loads(content)
    except (ValueError, RecursionError) as exc:
        raise ValueError("Transcript must be valid JSON.") from exc

    if isinstance(bundle, dict) and bundle.get("format") == "magnitude-transcript":
        if type(bundle.get("version")) is not int or bundle["version"] != 1:
            raise ValueError("Expected a Magnitude transcript v1 export.")
        return [(None, _parse_messages(bundle.get("messages"), upstream=False))]

    native_bundle = isinstance(bundle, dict) and bundle.get("format") == "magnitude-transcript-bundle"
    if native_bundle:
        if type(bundle.get("version")) is not int or bundle["version"] != 1:
            raise ValueError("Expected a Magnitude transcript bundle v1.")
        conversations = bundle.get("conversations")
    elif isinstance(bundle, dict) and bundle.get("kind") == "chat-export":
        if (
            bundle.get("app") not in ("locally-uncensored", "lu")
            or type(bundle.get("version")) is not int
            or bundle["version"] != 1
        ):
            raise ValueError("Expected a Locally Uncensored chat-export v1 bundle.")
        conversations = bundle.get("conversations")
    else:
        conversations = bundle if isinstance(bundle, list) else [bundle]

    if not isinstance(conversations, list) or not 1 <= len(conversations) <= 100:
        raise ValueError("An import must contain between 1 and 100 conversations.")
    parsed = []
    for conversation in conversations:
        if (
            not isinstance(conversation, dict)
            or not isinstance(conversation.get("id"), str)
            or not isinstance(conversation.get("title"), str)
        ):
            raise ValueError("Expected a Magnitude or Locally Uncensored JSON conversation export.")
        title = _validate_text(conversation["title"])[:200]
        parsed.append((title, _parse_messages(conversation.get("messages"), upstream=not native_bundle)))
    return parsed


def _validate_text(text: object) -> str:
    if not isinstance(text, str):
        raise ValueError("Every message must contain text.")
    try:
        text.encode("utf-8")
    except UnicodeError as exc:
        raise ValueError("Transcript contains invalid Unicode.") from exc
    return text


def _parse_messages(messages: object, *, upstream: bool) -> list[dict[str, str]]:
    if not isinstance(messages, list) or not 1 <= len(messages) <= 4000:
        raise ValueError("A transcript must contain between 1 and 4,000 messages.")

    turns: list[dict[str, str]] = []
    for message in messages:
        if not isinstance(message, dict):
            raise ValueError("Expected a message object.")
        if upstream and message.get("role") in ("system", "tool"):
            continue
        if message.get("role") not in ("user", "assistant"):
            raise ValueError("Each message must be from the user or assistant.")
        text = _validate_text(message.get("content"))
        if message["role"] == "user":
            turns.append({"prompt": text})
        elif turns and "prompt" in turns[-1] and "text" not in turns[-1]:
            turns[-1]["text"] = text
        else:
            turns.append({"text": text})
    if not turns:
        raise ValueError("No user or assistant messages were found.")
    return turns


def transcript_fingerprint(turns: list[dict[str, str]]) -> str:
    """Return a deterministic lowercase SHA-256 hex digest for normalized (role, content) turns."""
    normalized: list[list[str]] = []
    for turn in turns:
        if "role" in turn and "content" in turn:
            normalized.append([turn["role"], turn["content"]])
        else:
            normalized.extend([m["role"], m["content"]] for m in _messages([turn]))
    canonical = json.dumps(
        normalized,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
