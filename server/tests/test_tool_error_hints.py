"""Tests for magnitude_subagent.tool_error_hints."""

from __future__ import annotations

import re

import pytest

from magnitude_subagent.tool_error_hints import explain_tool_error


def _assert_plain_short_hint(hint: str | None) -> str:
    assert isinstance(hint, str) and hint.strip()
    assert "`" not in hint
    assert not re.search(r"(^|\n)\s*#", hint)
    words = hint.split()
    assert len(words) <= 35
    return hint


@pytest.mark.parametrize(
    ("tool_name", "error_text"),
    [
        ("read_file", "Access denied: path is outside workspace root"),
        ("view_file", "Path escapes workspace boundary: outside allowed workspace"),
        ("write_file", "Refused write outside workspace directory"),
        ("edit_file", "Target path is outside the workspace"),
    ],
)
def test_outside_workspace_refusal_hint(tool_name: str, error_text: str) -> None:
    hint = _assert_plain_short_hint(explain_tool_error(tool_name, error_text))
    assert "workspace" in hint.lower()


@pytest.mark.parametrize("tool_name", ["read_file", "view_file"])
@pytest.mark.parametrize(
    "error_text",
    [
        "ENOENT: no such file or directory, open 'missing.py'",
        "File not found: src/nope.py",
    ],
)
def test_enoent_hint_on_read_or_view(tool_name: str, error_text: str) -> None:
    hint = _assert_plain_short_hint(explain_tool_error(tool_name, error_text))
    assert any(tok in hint.lower() for tok in ("path", "file", "list", "check", "exist"))


@pytest.mark.parametrize(
    ("tool_name", "error_text"),
    [
        ("list_dir", "EACCES: permission denied"),
        ("view_file", "EPERM: operation not permitted"),
        ("read_file", "EISDIR: illegal operation on a directory"),
        ("list_directory", "ENOTDIR: not a directory"),
        ("search_directory", "Invalid regex pattern: unterminated group"),
        ("grep_search", "Output truncated: too many matches in workspace"),
        ("view_file", "File is too large to read in full"),
        ("create_file", "EACCES: permission denied writing file"),
        ("write_file", "ENOSPC: no space left on device"),
        ("edit_file", "EROFS: read-only file system"),
    ],
)
def test_file_read_search_and_write_hints(tool_name: str, error_text: str) -> None:
    _assert_plain_short_hint(explain_tool_error(tool_name, error_text))


@pytest.mark.parametrize(
    "error_text",
    [
        "'foo' is not recognized as an internal or external command",
        "bash: ruff: command not found",
        "Command timed out after 30s",
        "Process failed with exit code 2",
        "Permission denied running script",
    ],
)
def test_shell_run_command_hints(error_text: str) -> None:
    _assert_plain_short_hint(explain_tool_error("run_command", error_text))


@pytest.mark.parametrize(
    ("tool_name", "error_text"),
    [
        ("fetch_url", "Blocked request to private IP / localhost"),
        ("read_url_content", "Connection refused to 127.0.0.1:8080"),
        ("read_url_content", "HTTP 404 Not Found"),
        ("fetch_url", "HTTP 403 Forbidden"),
        ("fetch_url", "Upstream returned HTTP 503 Service Unavailable"),
        ("search_web", "HTTP 429 Too Many Requests: rate limit exceeded"),
        ("search_web", "Search returned no results for query"),
    ],
)
def test_web_tool_hints(tool_name: str, error_text: str) -> None:
    _assert_plain_short_hint(explain_tool_error(tool_name, error_text))


@pytest.mark.parametrize(
    "error_text",
    [
        "ECONNREFUSED 10.0.0.5:9000",
        "Network unreachable while contacting endpoint",
        "Operation timed out (ETIMEDOUT)",
        "Request was aborted by caller",
    ],
)
def test_generic_catch_all_hints(error_text: str) -> None:
    _assert_plain_short_hint(explain_tool_error("custom_tool", error_text))


@pytest.mark.parametrize(
    ("tool_name", "error_text"),
    [
        ("read_file", "completely unrecognized custom diagnostic xyzzy"),
        ("", "ENOENT: no such file"),
        ("   ", "timed out"),
        ("read_file", ""),
        ("read_file", "   \n  "),
    ],
)
def test_unknown_or_blank_returns_none(tool_name: str, error_text: str) -> None:
    assert explain_tool_error(tool_name, error_text) is None
