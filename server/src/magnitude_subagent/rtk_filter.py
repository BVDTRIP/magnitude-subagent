"""Bounded, data-only RTK OSS v1.3.0 stdin filtering."""

from __future__ import annotations

import hashlib
import os
import platform
import subprocess
import sys
from pathlib import Path
from typing import Any

MAX_INPUT_BYTES = 64 * 1024
MAX_OUTPUT_BYTES = 64 * 1024
TIMEOUT_SECONDS = 3
# git-status is deliberately conservative; expose no delegated process-oriented filters.
ALLOWED_FILTERS = frozenset({"git-status"})
EXPECTED_SHA256 = "32f472f466b792232e763e420d3f8d07e82256ce4cf5aef7d832bc07be3a06ec"


class RtkFilterError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def supported_platform() -> bool:
    return sys.platform == 'win32' and platform.machine().lower() in {'amd64', 'x86_64'}


def _binary() -> tuple[Path, Path]:
    """Resolve only the package-owned artifact; never accept a caller path."""
    if getattr(sys, "frozen", False):
        root = Path(sys.executable).resolve().parent
    else:
        root = Path(__file__).resolve().parents[1] / "magnitude_subagent"
    binary = root / "vendor" / "rtk" / ("rtk.exe" if os.name == "nt" else "rtk")
    return binary, binary.parent


def filter_output(output: str, filter_name: str) -> dict:
    if not isinstance(output, str) or not isinstance(filter_name, str):
        raise RtkFilterError("invalid_input", "output and filter_name must be strings")
    if filter_name not in ALLOWED_FILTERS:
        raise RtkFilterError("invalid_filter", "filter_name is not allowed")
    try:
        raw = output.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise RtkFilterError("invalid_input", "output is not valid Unicode") from exc
    if len(raw) > MAX_INPUT_BYTES:
        raise RtkFilterError("limit_exceeded", "output exceeds the 64 KiB input limit")

    if not supported_platform():
        raise RtkFilterError("unavailable", "RTK OSS is packaged and verified only for Windows x64")
    binary, cwd = _binary()
    try:
        if binary.is_symlink() or not binary.is_file():
            raise OSError("bundled RTK executable is missing or not a regular file")
        if hashlib.sha256(binary.read_bytes()).hexdigest() != EXPECTED_SHA256:
            raise OSError("bundled RTK executable does not match the pinned v1.3.0 digest")
        completed = subprocess.run(
            [str(binary), "pipe", "--filter", filter_name],
            input=raw,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=TIMEOUT_SECONDS,
            cwd=cwd,
            shell=False,
            env={"PATH": os.defpath, "RTK_TELEMETRY_DISABLED": "1"},
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RtkFilterError("filter_failed", "RTK filter timed out; original output remains unchanged") from exc
    except OSError as exc:
        raise RtkFilterError("unavailable", "RTK binary verification or execution failed") from exc

    stdout, stderr = completed.stdout, completed.stderr
    if completed.returncode != 0:
        raise RtkFilterError("filter_failed", "RTK rejected the supplied text; original output remains unchanged")
    if len(stdout) > MAX_OUTPUT_BYTES or len(stderr) > 4096:
        raise RtkFilterError("limit_exceeded", "filtered output exceeds the 64 KiB output limit")
    try:
        filtered = stdout.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise RtkFilterError("filter_failed", "RTK returned non-UTF-8 output; original output remains unchanged") from exc
    return {"status": "ok", "filter": filter_name, "output": filtered}


def sdk_filter_output(
    output: object,
    *,
    filter_name: str | None = None,
    error: object = None,
) -> dict[str, Any]:
    """Optionally filter already-produced SDK result text; never inspect or run a command.

    The SDK post-tool hook is observation-only. Callers may pass its result data here,
    but only an explicitly selected git-status filter and recognizable plain-text
    ``git status`` output are eligible. Every skip or failure returns the original
    output unchanged alongside UTF-8 byte metrics when they can be measured.
    """
    input_bytes: int | None = None
    if isinstance(output, str):
        try:
            input_bytes = len(output.encode("utf-8"))
        except UnicodeEncodeError:
            pass

    result: dict[str, Any] = {
        "status": "unchanged",
        "output": output,
        "input_bytes": input_bytes,
        "output_bytes": input_bytes,
    }
    if error is not None:
        result.update(reason="tool_error", error=error)
        return result
    if not isinstance(output, str) or input_bytes is None:
        result["reason"] = "non_text_output"
        return result
    if filter_name != "git-status":
        result["reason"] = "filter_not_selected"
        return result
    if not _looks_like_git_status(output):
        result["reason"] = "unrecognized_output"
        return result

    try:
        filtered = filter_output(output, filter_name)
    except Exception:
        result["reason"] = "filter_unavailable_or_failed"
        return result

    if not isinstance(filtered, dict):
        result["reason"] = "filter_unavailable_or_failed"
        return result
    filtered_text = filtered.get("output")
    if filtered.get("status") != "ok" or not isinstance(filtered_text, str):
        result["reason"] = "filter_unavailable_or_failed"
        return result
    try:
        output_bytes = len(filtered_text.encode("utf-8"))
    except UnicodeEncodeError:
        result["reason"] = "filter_unavailable_or_failed"
        return result
    original_lines = [line.strip() for line in output.splitlines() if line.strip()]
    filtered_lines = [line.strip() for line in filtered_text.splitlines() if line.strip()]
    if (
        not filtered_lines
        or filtered_lines[0] not in {original_lines[0], original_lines[0].removeprefix("On ")}
        or original_lines[1:] != filtered_lines[1:]
        or output_bytes >= input_bytes
    ):
        result["reason"] = "no_lossless_reduction"
        return result

    result.update(
        status="filtered",
        filter=filter_name,
        output=filtered_text,
        output_bytes=output_bytes,
    )
    return result


def _looks_like_git_status(output: str) -> bool:
    """Accept only ordinary human-readable git-status headers, never arbitrary text."""
    if not output or any(ord(char) < 32 and char not in "\r\n\t" for char in output):
        return False
    first_line = output.splitlines()[0] if output.splitlines() else ""
    return first_line.startswith(("On branch ", "HEAD detached at ", "HEAD detached from "))


def rtk_git_status(output: str) -> dict[str, Any]:
    """Filter supplied git status text and report before/after UTF-8 bytes."""
    return sdk_filter_output(output, filter_name="git-status")