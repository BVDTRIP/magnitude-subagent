"""Tests for conversation forking and normalized search provider seam (Task 10)."""

from __future__ import annotations

import json

import pytest

from magnitude_subagent.agent_runner import SessionStore
from magnitude_subagent.codemode_client import CodemodeError
from magnitude_subagent.magnitude_client import MagnitudeClient
from magnitude_subagent.main import create_server
from magnitude_subagent.search_providers import (
    SEARCH_PROVIDER_IDS,
    normalize_provider,
    normalize_search_response,
    search_provider_catalog,
    validate_searxng_url,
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


def test_fork_session_copies_prefix_and_leaves_original_untouched(tmp_path):
    store = SessionStore(tmp_path)
    orig_id = "orig-session-1"
    store.save_metadata(
        orig_id,
        {
            "model": "qwen-9b",
            "mode": "coding",
            "workspace": str(tmp_path),
            "title": "Original Session",
        },
    )
    for idx in (1, 2, 3):
        store.append_turn(
            orig_id,
            {"prompt": f"prompt {idx}", "text": f"reply {idx}", "tool_calls": []},
        )

    fork_id = store.fork_session(orig_id, up_to_turn=2)
    assert fork_id.startswith("fork-")
    assert fork_id != orig_id

    # Original session remains untouched with 3 turns.
    orig_turns = store.load_transcript(orig_id, strict=True)
    orig_meta = store.load_metadata(orig_id)
    assert len(orig_turns) == 3
    assert [t["prompt"] for t in orig_turns] == ["prompt 1", "prompt 2", "prompt 3"]
    assert orig_meta.get("turn_count") == 3
    assert "forked_from" not in orig_meta

    # Fork has 2 turns and required fork metadata.
    fork_turns = store.load_transcript(fork_id, strict=True)
    fork_meta = store.load_metadata(fork_id)
    assert len(fork_turns) == 2
    assert [t["prompt"] for t in fork_turns] == ["prompt 1", "prompt 2"]
    assert fork_meta["forked_from"] == orig_id
    assert fork_meta["forked_at_turn"] == 2
    assert fork_meta["archive"] is True
    assert fork_meta["mode"] == "archive"
    assert fork_meta["source_format"] == "magnitude_fork"
    assert fork_meta["turn_count"] == 2
    assert fork_meta["last_prompt"] == "prompt 2"
    assert fork_meta["last_reply"] == "reply 2"


def test_fork_session_rejects_traversal_and_invalid_turn_index(tmp_path):
    store = SessionStore(tmp_path)
    orig_id = "orig-session-2"
    store.save_metadata(orig_id, {"model": "qwen-9b", "mode": "chat"})
    store.append_turn(orig_id, {"prompt": "p1", "text": "r1", "tool_calls": []})
    store.append_turn(orig_id, {"prompt": "p2", "text": "r2", "tool_calls": []})

    with pytest.raises(ValueError, match="Invalid conversation_id"):
        store.fork_session("../evil", up_to_turn=1)

    for bad_turn in (0, 99, True):
        with pytest.raises(ValueError):
            store.fork_session(orig_id, up_to_turn=bad_turn)

    with pytest.raises(ValueError, match="Unknown conversation_id"):
        store.fork_session("missing-session", up_to_turn=1)


def test_normalize_provider_falls_back_to_auto():
    for provider in SEARCH_PROVIDER_IDS:
        assert normalize_provider(provider) == provider
        assert normalize_provider(f"  {provider.upper()}  ") == provider

    for unknown in (None, "", "   ", "google", "bing", "perplexity"):
        assert normalize_provider(unknown) == "auto"


def test_validate_searxng_url_enforces_loopback_by_default():
    assert validate_searxng_url("http://127.0.0.1:8080/") == "http://127.0.0.1:8080"
    assert validate_searxng_url("http://localhost:8888") == "http://localhost:8888"

    with pytest.raises(CodemodeError) as exc_info:
        validate_searxng_url("https://searx.example.com")
    assert exc_info.value.code == "remote_endpoint_forbidden"

    assert (
        validate_searxng_url("https://searx.example.com/", allow_remote=True)
        == "https://searx.example.com"
    )


def test_normalize_search_response_distinguishes_no_results_and_unavailable():
    unavail = normalize_search_response(
        [{"title": "Ignored", "url": "https://example.com"}],
        provider="exa",
        error="connection refused",
    )
    assert unavail == {
        "status": "unavailable",
        "provider": "exa",
        "results": [],
        "error": "connection refused",
    }

    empty_none = normalize_search_response(None, provider="duckduckgo")
    assert empty_none == {
        "status": "no_results",
        "provider": "duckduckgo",
        "results": [],
        "error": None,
    }

    empty_list = normalize_search_response([], provider="unknown-provider")
    assert empty_list == {
        "status": "no_results",
        "provider": "auto",
        "results": [],
        "error": None,
    }

    ok_res = normalize_search_response(
        [
            {"title": "Valid Hit", "url": "https://example.com/1", "snippet": "A snippet"},
            {"title": "Missing URL"},
            {"url": "https://example.com/no-title", "snippet": "skip me"},
            {"title": "No Snippet", "url": "https://example.com/2"},
        ],
        provider="wikipedia",
    )
    assert ok_res == {
        "status": "ok",
        "provider": "wikipedia",
        "results": [
            {
                "title": "Valid Hit",
                "url": "https://example.com/1",
                "snippet": "A snippet",
                "provider": "wikipedia",
            },
            {
                "title": "No Snippet",
                "url": "https://example.com/2",
                "snippet": "",
                "provider": "wikipedia",
            },
        ],
        "error": None,
    }


def test_search_provider_catalog_exposes_no_secret_values(monkeypatch):
    brave_secret = "BSA-super-secret-brave-value-999"
    tavily_secret = "tvly-super-secret-tavily-value-888"
    monkeypatch.setenv("BRAVE_API_KEY", brave_secret)
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)

    catalog = search_provider_catalog()
    serialized = json.dumps(catalog)
    assert brave_secret not in serialized
    assert tavily_secret not in serialized

    by_id = {entry["id"]: entry for entry in catalog}
    assert set(SEARCH_PROVIDER_IDS).issubset(by_id.keys())

    assert by_id["brave"]["requires_key"] is True
    assert by_id["brave"]["env_var"] == "BRAVE_API_KEY"
    assert by_id["brave"]["configured"] is True

    assert by_id["tavily"]["requires_key"] is True
    assert by_id["tavily"]["env_var"] == "TAVILY_API_KEY"
    assert by_id["tavily"]["configured"] is False

    for free_id in ("auto", "exa", "you", "searxng", "duckduckgo", "wikipedia"):
        assert by_id[free_id]["requires_key"] is False


@pytest.mark.asyncio
async def test_mcp_fork_and_search_providers_tools_registered(tmp_path, monkeypatch):
    monkeypatch.setenv("BRAVE_API_KEY", "secret-do-not-leak")
    store = SessionStore(tmp_path)
    store.save_metadata("conv-1", {"model": "m1", "mode": "chat"})
    store.append_turn("conv-1", {"prompt": "p1", "text": "r1", "tool_calls": []})
    store.append_turn("conv-1", {"prompt": "p2", "text": "r2", "tool_calls": []})

    server = create_server(
        magnitude_client=MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1"),
        task_manager=TaskManager(max_concurrent=1),
        session_store=store,
    )
    tools = {t.name: t for t in await server.list_tools()}
    assert "magnitude_fork_conversation" in tools
    assert "magnitude_search_providers" in tools
    assert not tools["magnitude_fork_conversation"].meta
    assert not tools["magnitude_search_providers"].meta

    forked = _extract_payload(
        await server.call_tool(
            "magnitude_fork_conversation",
            {"conversation_id": "conv-1", "up_to_turn": 1},
        )
    )
    assert forked["status"] == "ok"
    assert forked["forked_from"] == "conv-1"
    assert forked["forked_at_turn"] == 1
    assert forked["archive"] is True
    assert store.load_metadata(forked["conversation_id"])["mode"] == "archive"
    assert len(store.load_transcript(forked["conversation_id"], strict=True)) == 1
    assert len(store.load_transcript("conv-1", strict=True)) == 2

    resumed = _extract_payload(
        await server.call_tool(
            "magnitude_send_message",
            {"conversation_id": forked["conversation_id"], "message": "should fail"},
        )
    )
    assert resumed["status"] == "error"
    assert resumed["error"] == "archived_conversation"
    assert len(store.load_transcript(forked["conversation_id"], strict=True)) == 1
    assert store.load_metadata(forked["conversation_id"])["forked_from"] == "conv-1"

    bad_fork = _extract_payload(
        await server.call_tool(
            "magnitude_fork_conversation",
            {"conversation_id": "../evil", "up_to_turn": 1},
        )
    )
    assert bad_fork["status"] == "error"
    assert bad_fork["error"] == "invalid_conversation"

    providers = _extract_payload(await server.call_tool("magnitude_search_providers", {}))
    assert providers["status"] == "ok"
    assert "secret-do-not-leak" not in json.dumps(providers)
    assert any(p["id"] == "brave" and p["configured"] is True for p in providers["providers"])
