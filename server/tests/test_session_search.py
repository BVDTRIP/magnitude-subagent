"""Tests for ranked cross-session transcript search (RS-08)."""

from __future__ import annotations

import json
import time

import pytest

from magnitude_subagent.agent_runner import SessionStore
from magnitude_subagent.magnitude_client import MagnitudeClient
from magnitude_subagent.main import create_server
from magnitude_subagent.session_search import (
    STOPWORDS,
    build_excerpt,
    extract_query_terms,
    rank_session_hits,
)
from magnitude_subagent.task_manager import TaskManager


def _extract_payload(call_result) -> dict:
    if isinstance(call_result, dict):
        return call_result
    if isinstance(call_result, tuple) and len(call_result) == 2 and isinstance(call_result[1], dict):
        return call_result[1]
    if isinstance(call_result, list) and call_result:
        first = call_result[0]
        text = getattr(first, "text", None)
        if isinstance(text, str):
            return json.loads(text)
    if hasattr(call_result, "structuredContent") and isinstance(call_result.structuredContent, dict):
        return call_result.structuredContent
    if hasattr(call_result, "content") and call_result.content:
        return json.loads(call_result.content[0].text)
    raise AssertionError(f"Unexpected call_tool return format: {call_result!r}")


def test_ranks_title_and_phrase_matches_above_single_word_hits():
    now = 1_735_000_000.0
    sessions = [
        {
            "conversation_id": "sess-single",
            "title": "Misc notes",
            "updated_at": now + 100,
            "turns": [
                {
                    "prompt": "We discussed caching once.",
                    "text": "Sure, let's talk about caching strategies.",
                }
            ],
        },
        {
            "conversation_id": "sess-phrase",
            "title": "Backend work",
            "updated_at": now + 50,
            "turns": [
                {
                    "prompt": "Check redis caching invalidation.",
                    "text": "The redis caching layer needs TTL tuning.",
                }
            ],
        },
        {
            "conversation_id": "sess-title-and-phrase",
            "title": "Redis caching architecture",
            "updated_at": now,
            "turns": [
                {
                    "prompt": "How should we design redis caching?",
                    "text": "Use redis caching with bounded keys.",
                }
            ],
        },
    ]

    result = rank_session_hits("redis caching", sessions)
    assert result["status"] == "ok"
    assert result["terms"] == ["redis", "caching"]
    matches = result["matches"]
    assert [m["conversation_id"] for m in matches] == [
        "sess-title-and-phrase",
        "sess-phrase",
        "sess-single",
    ]
    # sess-title-and-phrase: 2 terms + 2*2 title + 3 phrase = 9
    # sess-phrase: 2 terms + 0 title + 3 phrase = 5
    # sess-single: 1 term + 0 title + 0 phrase = 1
    assert [m["score"] for m in matches] == [9, 5, 1]
    assert matches[0]["title"] == "Redis caching architecture"
    assert matches[0]["date"] == "2024-12-24"
    assert matches[0]["role"] in {"user", "assistant"}
    assert "redis caching" in matches[0]["excerpt"].lower()


def test_excludes_active_conversation_and_clamps_limit_1_to_10():
    base_ts = 1_735_000_000.0
    sessions = [
        {
            "conversation_id": f"conv-{i:02d}",
            "title": f"Session {i}",
            "updated_at": base_ts + i,
            "turns": [{"prompt": f"Inspect websocket retry #{i}", "text": "Done."}],
        }
        for i in range(15)
    ]

    excluded = rank_session_hits(
        "websocket retry",
        sessions,
        exclude_conversation_id="conv-14",
        limit=50,
    )
    assert len(excluded["matches"]) == 10
    returned_ids = [m["conversation_id"] for m in excluded["matches"]]
    assert "conv-14" not in returned_ids
    # Tie-break on updated_at DESC -> conv-13 down to conv-04
    assert returned_ids == [f"conv-{i:02d}" for i in range(13, 3, -1)]

    clamped_low = rank_session_hits("websocket retry", sessions, limit=0)
    assert len(clamped_low["matches"]) == 1
    assert clamped_low["matches"][0]["conversation_id"] == "conv-14"


def test_rejects_stopword_only_query_with_query_too_vague(tmp_path):
    assert "chat" in STOPWORDS
    assert "chats" in STOPWORDS
    assert extract_query_terms("the and for chat chats con und a to") == []
    assert len(extract_query_terms(" ".join(f"term{i}" for i in range(25)))) == 16

    with pytest.raises(ValueError, match="query_too_vague"):
        rank_session_hits("the and chat chats", [])

    store = SessionStore(tmp_path)
    with pytest.raises(ValueError, match="query_too_vague"):
        store.search_sessions("   ")
    with pytest.raises(ValueError, match="query_too_vague"):
        store.search_sessions("the with chat")


def test_skips_corrupt_transcript_files_without_failing_search(tmp_path):
    store = SessionStore(tmp_path)

    # Valid session
    store.save_metadata("good-conv", {"title": "SQLite migration", "model": "m1"})
    store.append_turn(
        "good-conv",
        {"prompt": "How do we migrate sqlite indexes?", "text": "Use WAL mode and explicit transactions."},
    )

    # Corrupt transcript JSON
    store.save_metadata("corrupt-json", {"title": "Broken", "model": "m1"})
    (tmp_path / "corrupt-json.transcript.json").write_text("{not valid json", encoding="utf-8")

    # Non-list transcript JSON
    store.save_metadata("non-list", {"title": "Dict transcript", "model": "m1"})
    (tmp_path / "non-list.transcript.json").write_text('{"unexpected": true}', encoding="utf-8")

    # Corrupt meta JSON
    (tmp_path / "corrupt-meta.meta.json").write_text("{broken", encoding="utf-8")

    result = store.search_sessions("sqlite indexes")
    assert result["status"] == "ok"
    assert len(result["matches"]) == 1
    assert result["matches"][0]["conversation_id"] == "good-conv"


@pytest.mark.asyncio
async def test_mcp_search_sessions_tool_registered_and_returns_bounded_excerpts(tmp_path):
    store = SessionStore(tmp_path)
    long_prefix = "alpha " * 60
    long_suffix = " omega" * 60
    long_reply = f"{long_prefix}   telemetry\n\tpipeline   canary   {long_suffix}"

    store.save_metadata("conv-old", {"title": "Telemetry pipeline notes", "model": "m1"})
    store.append_turn("conv-old", {"prompt": "Check logs", "text": long_reply})

    time.sleep(0.01)
    store.save_metadata("conv-active", {"title": "Telemetry pipeline active", "model": "m1"})
    store.append_turn("conv-active", {"prompt": "telemetry pipeline active", "text": "active reply"})

    server = create_server(
        magnitude_client=MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1"),
        task_manager=TaskManager(max_concurrent=1),
        session_store=store,
    )
    tools = {t.name: t for t in await server.list_tools()}
    assert "magnitude_search_sessions" in tools
    assert (tools["magnitude_search_sessions"].meta or {}) == {}

    res = _extract_payload(
        await server.call_tool(
            "magnitude_search_sessions",
            {
                "query": "telemetry pipeline",
                "exclude_conversation_id": "  conv-active  ",
                "limit": 5,
            },
        )
    )
    assert res["status"] == "ok"
    assert len(res["matches"]) == 1
    hit = res["matches"][0]
    assert hit["conversation_id"] == "conv-old"
    assert hit["role"] == "assistant"
    assert len(hit["excerpt"]) <= 240
    assert hit["excerpt"].startswith("…")
    assert hit["excerpt"].endswith("…")
    assert "\n" not in hit["excerpt"] and "\t" not in hit["excerpt"]
    assert "telemetry pipeline" in hit["excerpt"].lower()

    # Verify build_excerpt direct length cap even with large window
    direct = build_excerpt(long_reply, long_reply.lower().find("telemetry"), window=300)
    assert len(direct) <= 240

    # Vague query returns structured error payload
    vague = _extract_payload(
        await server.call_tool("magnitude_search_sessions", {"query": "the chat and"})
    )
    assert vague["status"] == "error"
    assert vague["error"] == "query_too_vague"
