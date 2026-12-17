"""Unit tests for transcript export, import, and deduplication fingerprinting."""

from __future__ import annotations

import json

import pytest

from magnitude_subagent.agent_runner import SessionStore
from magnitude_subagent.main import create_server
from magnitude_subagent.session_export import transcript_fingerprint


def _extract_payload(call_result) -> dict:
    if isinstance(call_result, dict):
        return call_result
    if hasattr(call_result, "structuredContent") and isinstance(call_result.structuredContent, dict):
        return call_result.structuredContent
    return json.loads(call_result.content[0].text)


def test_transcript_fingerprint_is_deterministic_and_ignores_extra_keys() -> None:
    a = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]
    b = [{"role": "user", "content": "hi", "extra": "ignored"}, {"role": "assistant", "content": "hello"}]
    fp_a = transcript_fingerprint(a)
    assert len(fp_a) == 64
    assert fp_a == fp_a.lower()
    assert fp_a == transcript_fingerprint(b)
    assert fp_a != transcript_fingerprint(list(reversed(a)))


def test_session_store_import_transcript_deduplicates_by_fingerprint(tmp_path) -> None:
    store = SessionStore(tmp_path)
    turns = [{"prompt": "hi", "text": "hello"}]
    cid_first = store.import_transcript(turns, title="First")
    cid_second = store.import_transcript(turns, title="Second")

    assert cid_second == cid_first
    assert len(store.list_sessions()) == 1
    assert store.load_metadata(cid_first)["fingerprint"] == transcript_fingerprint(turns)


@pytest.mark.asyncio
async def test_import_conversation_skips_duplicates_and_reports_count(tmp_path) -> None:
    store = SessionStore(tmp_path)
    server = create_server(session_store=store)
    single = {
        "format": "magnitude-transcript",
        "version": 1,
        "messages": [
            {"role": "user", "content": "Hi"},
            {"role": "assistant", "content": "Hello"},
        ],
    }

    first = _extract_payload(await server.call_tool(
        "magnitude_import_conversation", {"content": json.dumps(single)},
    ))
    assert first["status"] == "ok"
    assert first["skipped_duplicates"] == 0
    assert len(first["conversation_ids"]) == 1

    duplicate = _extract_payload(await server.call_tool(
        "magnitude_import_conversation", {"content": json.dumps(single)},
    ))
    assert duplicate["status"] == "ok"
    assert duplicate["skipped_duplicates"] == 1
    assert duplicate["conversation_ids"] == []
    assert duplicate["conversation_id"] == first["conversation_id"]
    assert len(store.list_sessions()) == 1

    mixed_bundle = {
        "format": "magnitude-transcript-bundle",
        "version": 1,
        "conversations": [
            {"id": "dup", "title": "Dup", "messages": single["messages"]},
            {"id": "fresh", "title": "Fresh", "messages": [{"role": "user", "content": "New"}]},
        ],
    }
    mixed = _extract_payload(await server.call_tool(
        "magnitude_import_conversation", {"content": json.dumps(mixed_bundle)},
    ))
    assert mixed["status"] == "ok"
    assert mixed["skipped_duplicates"] == 1
    assert len(mixed["conversation_ids"]) == 1
    assert len(store.list_sessions()) == 2
