"""Bounded, data-only RTK OSS v1.3.0 stdin filtering."""

from __future__ import annotations

import hashlib
import os
import platform
import subprocess
import sys
from pathlib import Path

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
