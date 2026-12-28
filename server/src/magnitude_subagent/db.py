"""Shared SQLite WAL connection helper and atomic text file writer."""

from __future__ import annotations

import os
import sqlite3
import tempfile
from pathlib import Path


def connect_db(path: Path, *, busy_timeout_ms: int = 1000) -> sqlite3.Connection:
    """Open a SQLite connection configured with WAL mode and busy timeout."""
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=busy_timeout_ms / 1000.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
    return conn


def write_text_atomic(path: Path, content: str) -> None:
    """Write UTF-8 text to a temp file in `path.parent` and atomically replace `path`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(content.encode("utf-8"))
            tmp.flush()
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
