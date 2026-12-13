"""SQLite-backed staged workspace changes with unified diff preview and stale-file guard."""

from __future__ import annotations

import difflib
import hashlib
import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4


class StagedChangeStore:
    """Persist staged file edits with SHA-256 stale-file checks before disk apply."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @staticmethod
    def _resolve_workspace(workspace: str) -> Path:
        path = Path(workspace)
        if not path.is_absolute():
            raise ValueError("An absolute workspace directory is required.")
        try:
            resolved = path.resolve(strict=True)
            if not resolved.is_dir():
                raise ValueError("The workspace must be an existing directory.")
        except (OSError, RuntimeError) as exc:
            raise ValueError("The workspace must be a resolvable directory.") from exc
        return resolved

    @staticmethod
    def _resolve_target(resolved_ws: Path, rel_path: str) -> tuple[Path, str]:
        cleaned = (rel_path or "").strip()
        candidate = Path(cleaned)
        if not cleaned or candidate.is_absolute() or candidate.drive:
            raise ValueError("rel_path must be a non-empty relative path inside workspace.")
        try:
            target = (resolved_ws / candidate).resolve(strict=False)
        except (OSError, RuntimeError) as exc:
            raise ValueError("Target path could not be resolved inside workspace.") from exc
        if target == resolved_ws or not target.is_relative_to(resolved_ws):
            raise ValueError("Path escapes the declared workspace.")
        if target.exists() and target.is_dir():
            raise ValueError("Target path must be a file, not a directory.")
        return target, target.relative_to(resolved_ws).as_posix()

    @contextmanager
    def _connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("""
                CREATE TABLE IF NOT EXISTS staged_changes (
                    id TEXT PRIMARY KEY,
                    workspace TEXT NOT NULL,
                    rel_path TEXT NOT NULL,
                    base_sha256 TEXT NOT NULL,
                    new_content TEXT NOT NULL,
                    diff TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at INTEGER NOT NULL DEFAULT (unixepoch()),
                    applied_at INTEGER
                )
            """)
            yield db

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "workspace": row["workspace"],
            "rel_path": row["rel_path"],
            "base_sha256": row["base_sha256"],
            "diff": row["diff"],
            "status": row["status"],
            "created_at": row["created_at"],
            "applied_at": row["applied_at"],
        }

    def stage(self, workspace: str, rel_path: str, new_content: str) -> dict[str, Any]:
        if not isinstance(new_content, str):
            raise ValueError("new_content must be a string.")
        resolved_ws = self._resolve_workspace(workspace)
        target, canonical_rel = self._resolve_target(resolved_ws, rel_path)
        scope = os.path.normcase(str(resolved_ws))

        if target.exists():
            old_bytes = target.read_bytes()
            base_sha256 = hashlib.sha256(old_bytes).hexdigest()
            try:
                old_text = old_bytes.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError("Only UTF-8 text files can be staged.") from exc
        else:
            base_sha256 = ""
            old_text = ""

        diff = "".join(
            difflib.unified_diff(
                old_text.splitlines(keepends=True),
                new_content.splitlines(keepends=True),
                fromfile=f"a/{canonical_rel}",
                tofile=f"b/{canonical_rel}",
            )
        )
        change_id = uuid4().hex
        with self._connect() as db:
            db.execute(
                """
                INSERT INTO staged_changes
                    (id, workspace, rel_path, base_sha256, new_content, diff, status)
                VALUES (?, ?, ?, ?, ?, ?, 'staged')
                """,
                (change_id, scope, canonical_rel, base_sha256, new_content, diff),
            )
            row = db.execute("SELECT * FROM staged_changes WHERE id = ?", (change_id,)).fetchone()
            assert row is not None
            return self._row_to_dict(row)

    def apply(self, change_id: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT * FROM staged_changes WHERE id = ?", (change_id,)).fetchone()
        if row is None:
            raise KeyError(change_id)
        if row["status"] != "staged":
            raise ValueError(f"already_{row['status']}: change {change_id} is {row['status']}.")

        resolved_ws = self._resolve_workspace(row["workspace"])
        target, _ = self._resolve_target(resolved_ws, row["rel_path"])

        existed = target.exists()
        backup_bytes = target.read_bytes() if existed else b""
        current_sha256 = hashlib.sha256(backup_bytes).hexdigest() if existed else ""
        if current_sha256 != row["base_sha256"]:
            raise ValueError(
                f"stale_file: {row['rel_path']} changed on disk since staging."
            )

        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            target.write_bytes(row["new_content"].encode("utf-8"))
            with self._connect() as db:
                updated = db.execute(
                    """
                    UPDATE staged_changes
                    SET status = 'applied', applied_at = unixepoch()
                    WHERE id = ? AND status = 'staged'
                    """,
                    (change_id,),
                )
                if updated.rowcount != 1:
                    raise ValueError(f"already_applied: change {change_id} is no longer staged.")
                applied_row = db.execute(
                    "SELECT * FROM staged_changes WHERE id = ?", (change_id,)
                ).fetchone()
                assert applied_row is not None
                return self._row_to_dict(applied_row)
        except Exception:
            # Roll back disk mutation so failed apply leaves the workspace clean.
            if existed:
                target.write_bytes(backup_bytes)
            elif target.exists():
                target.unlink()
            raise

    def discard(self, change_id: str) -> bool:
        with self._connect() as db:
            return (
                db.execute(
                    "DELETE FROM staged_changes WHERE id = ? AND status = 'staged'",
                    (change_id,),
                ).rowcount
                == 1
            )

    def list(self, workspace: str | None = None, *, status: str | None = "staged") -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if workspace is not None:
            scope = os.path.normcase(str(self._resolve_workspace(workspace)))
            clauses.append("workspace = ?")
            params.append(scope)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as db:
            rows = db.execute(
                f"SELECT * FROM staged_changes {where} ORDER BY created_at DESC, rowid DESC",
                tuple(params),
            ).fetchall()
            return [self._row_to_dict(row) for row in rows]
