"""Tests for script-aware token estimation and turn context compaction."""

from __future__ import annotations

from magnitude_subagent.context_compaction import compact_turns, estimate_tokens


def test_estimate_tokens_script_aware() -> None:
    assert estimate_tokens("") == 0

    ascii_text = "abcdefgh"  # 8 chars
    cjk_text = "你好世界你好世界"  # 8 chars
    assert len(ascii_text) == len(cjk_text)
    assert estimate_tokens(cjk_text) > estimate_tokens(ascii_text)

    ascii_short = "abcd"  # 4 chars
    emoji_text = "😀🎉🚀🔥"  # 4 chars
    assert len(ascii_short) == len(emoji_text)
    assert estimate_tokens(emoji_text) > estimate_tokens(ascii_short)


def test_compact_turns_empty_and_under_keep_recent() -> None:
    empty = compact_turns([])
    assert empty == {
        "summary": "",
        "kept_turns": [],
        "compacted_count": 0,
        "estimated_tokens_before": 0,
        "estimated_tokens_after": 0,
    }

    turns = [
        {"prompt": "Hello", "text": "Hi there", "tool_calls": []},
        {"prompt": "Status?", "text": "All good", "tool_calls": [{"name": "magnitude_status"}]},
    ]
    res = compact_turns(turns, keep_recent=4)
    assert res["summary"] == ""
    assert res["kept_turns"] == turns
    assert res["compacted_count"] == 0
    assert res["estimated_tokens_before"] > 0
    assert res["estimated_tokens_after"] == res["estimated_tokens_before"]


def test_compact_turns_summarizes_older_and_respects_max_chars() -> None:
    turns = [
        {
            "prompt": f"Inspect module {i} " + ("detail " * 40),
            "text": f"Completed analysis for module {i} " + ("finding " * 40),
            "tool_calls": [{"name": "read_file"}, {"name": "search_dir"}],
        }
        for i in range(6)
    ]

    res = compact_turns(turns, keep_recent=2, max_chars=400)
    assert res["compacted_count"] == 4
    assert res["kept_turns"] == turns[-2:]
    assert len(res["summary"]) <= 400
    assert "User:" in res["summary"]
    assert "Assistant:" in res["summary"]
    assert "Tools: read_file, search_dir" in res["summary"]
    assert res["estimated_tokens_after"] < res["estimated_tokens_before"]


def test_compact_turns_keep_recent_zero_compacts_all() -> None:
    turns = [
        {"prompt": "First question", "text": "First answer"},
        {"prompt": "Second question", "text": "Second answer"},
    ]
    res = compact_turns(turns, keep_recent=0, max_chars=80)
    assert res["kept_turns"] == []
    assert res["compacted_count"] == 2
    assert len(res["summary"]) <= 80
