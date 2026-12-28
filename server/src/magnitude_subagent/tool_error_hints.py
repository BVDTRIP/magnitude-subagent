"""Actionable, plain-text recovery hints for common tool failures."""

from __future__ import annotations

import re

_READ_LIST_SEARCH_TOOLS = frozenset(
    {
        "read_file",
        "view_file",
        "view_file_outline",
        "view_code_item",
        "list_dir",
        "list_directory",
        "search_dir",
        "search_directory",
        "find_file",
        "find_by_name",
        "grep_search",
    }
)

_WRITE_EDIT_TOOLS = frozenset(
    {
        "write_file",
        "create_file",
        "edit_file",
        "replace_file_content",
        "multi_replace_file_content",
        "delete_file",
    }
)

_SHELL_TOOLS = frozenset({"run_command"})
_WEB_TOOLS = frozenset({"search_web", "read_url_content", "fetch_url"})

_Rule = tuple[re.Pattern[str], str]


def _compile(rules: tuple[tuple[str, str], ...]) -> tuple[_Rule, ...]:
    return tuple((re.compile(pattern, re.IGNORECASE), hint) for pattern, hint in rules)


_READ_RULES = _compile(
    (
        (
            r"outside\s+(?:the\s+|allowed\s+)?workspace|escapes\s+(?:the\s+)?workspace",
            "Path is outside the allowed workspace. Use a path inside the workspace.",
        ),
        (
            r"\benoent\b|no such file or directory|file not found|path does not exist|cannot find the path",
            "Path not found. Check spelling or list the parent directory first.",
        ),
        (
            r"\beacces\b|\beperm\b|permission denied|access is denied",
            "Permission denied for this path. Try a readable workspace file.",
        ),
        (
            r"\beisdir\b|is a directory",
            "Target is a directory, not a file. List the directory instead.",
        ),
        (
            r"\benotdir\b|not a directory",
            "Parent path is not a directory. Verify the directory segments.",
        ),
        (
            r"invalid regex|invalid regular expression|bad pattern|unterminated (?:group|subpattern|character set)",
            "Invalid search regex. Escape special characters or use a plain literal query.",
        ),
        (
            r"too large|file size exceeds|exceeds maximum|too many matches|output truncated",
            "Result or file is too large. Narrow the query or read fewer lines.",
        ),
    )
)

_WRITE_RULES = _compile(
    (
        (
            r"outside\s+(?:the\s+|allowed\s+)?workspace|escapes\s+(?:the\s+)?workspace",
            "Path is outside the allowed workspace. Write only inside the configured workspace.",
        ),
        (
            r"\beacces\b|\beperm\b|permission denied|access is denied",
            "Write permission denied. Check permissions or target a writable workspace path.",
        ),
        (
            r"\benospc\b|no space left on device|disk full",
            "No disk space left. Free disk space or write smaller output.",
        ),
        (
            r"\berofs\b|read-only file\s?system",
            "Filesystem is read-only. Target a writable directory inside the workspace.",
        ),
        (
            r"\benoent\b|no such file or directory|file not found",
            "Target file or parent directory not found. Verify the path first.",
        ),
    )
)

_SHELL_RULES = _compile(
    (
        (
            r"not recognized|command not found|no such file or directory",
            "Executable not found. Check the binary name, PATH, or virtual environment.",
        ),
        (
            r"timed out|\betimedout\b|timeout",
            "Command timed out. Split the work into smaller steps or narrow the scope.",
        ),
        (
            r"exit code|non-zero exit|exit status",
            "Command exited non-zero. Inspect stderr and fix the failing step before retrying.",
        ),
        (
            r"permission denied|\beacces\b|\beperm\b|access is denied",
            "Command lacked permission. Avoid privileged actions and stay inside the workspace.",
        ),
    )
)

_WEB_RULES = _compile(
    (
        (
            r"private ip|localhost|127\.0\.0\.1|loopback|connection refused|\beconnrefused\b|\brefused\b",
            "Local or private addresses are blocked or refused. Use a reachable public URL.",
        ),
        (
            r"\b404\b|not found",
            "Resource returned 404 Not Found. Verify the URL or search for an updated link.",
        ),
        (
            r"\b403\b|forbidden",
            "Access forbidden (403). Try another source or search query.",
        ),
        (
            r"\b50\d\b|\b5xx\b|internal server error|bad gateway|service unavailable|gateway timeout",
            "Remote server returned a 5xx error. Retry briefly or use an alternate source.",
        ),
        (
            r"\b429\b|rate limit|too many requests",
            "Rate limited (429). Wait before retrying or reduce request frequency.",
        ),
        (
            r"no results|0 results|no matches found",
            "Search returned no results. Broaden the query or use different keywords.",
        ),
    )
)

_GENERIC_RULES = _compile(
    (
        (
            r"\beconnrefused\b|\beconnreset\b|\benotfound\b|network|connection refused|connection error",
            "Network connection failed. Check service availability or connectivity before retrying.",
        ),
        (
            r"timed out|\betimedout\b|deadline exceeded",
            "Operation timed out. Narrow the request scope or retry with smaller input.",
        ),
        (
            r"\baborted\b|\bcancelled\b|\bcanceled\b",
            "Operation was aborted. Check the cancellation cause or retry cleanly.",
        ),
    )
)


def _match_rules(rules: tuple[_Rule, ...], error_text: str) -> str | None:
    for pattern, hint in rules:
        if pattern.search(error_text):
            return hint
    return None


def explain_tool_error(tool_name: str, error_text: str) -> str | None:
    """Return a short plain-text recovery hint for a known tool failure, or None."""
    if not isinstance(tool_name, str) or not tool_name.strip():
        return None
    if not isinstance(error_text, str) or not error_text.strip():
        return None

    normalized_tool = tool_name.strip().lower()
    if normalized_tool in _READ_LIST_SEARCH_TOOLS:
        hint = _match_rules(_READ_RULES, error_text)
        if hint is not None:
            return hint
    elif normalized_tool in _WRITE_EDIT_TOOLS:
        hint = _match_rules(_WRITE_RULES, error_text)
        if hint is not None:
            return hint
    elif normalized_tool in _SHELL_TOOLS:
        hint = _match_rules(_SHELL_RULES, error_text)
        if hint is not None:
            return hint
    elif normalized_tool in _WEB_TOOLS:
        hint = _match_rules(_WEB_RULES, error_text)
        if hint is not None:
            return hint

    return _match_rules(_GENERIC_RULES, error_text)
