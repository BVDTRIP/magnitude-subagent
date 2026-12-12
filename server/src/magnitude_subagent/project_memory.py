import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4


class ProjectMemory:
    """An explicit local memory catalog scoped to canonical workspace paths."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @staticmethod
    def scope(workspace: str) -> str:
        path = Path(workspace)
        if not path.is_absolute():
            raise ValueError("An absolute workspace directory is required.")
        try:
            resolved = path.resolve(strict=True)
            if not resolved.is_dir():
                raise ValueError("The workspace must be an existing directory.")
        except (OSError, RuntimeError) as exc:
            raise ValueError("The workspace must be a resolvable directory.") from exc
        return os.path.normcase(str(resolved))

    @contextmanager
    def _connect(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.row_factory = sqlite3.Row
            db.create_function("casefold", 1, str.casefold, deterministic=True)
            db.execute("""
                CREATE TABLE IF NOT EXISTS project_memory (
                    workspace TEXT NOT NULL,
                    id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    source TEXT NOT NULL,
                    updated_at INTEGER NOT NULL DEFAULT (unixepoch()),
                    PRIMARY KEY (workspace, id)
                )
            """)
            yield db

    def save(self, workspace: str, title: str, content: str, source: str, memory_id: str | None) -> str:
        scope = self.scope(workspace)
        title, content, source = title.strip(), content.strip(), source.strip()
        for value, maximum, field in ((title, 200, "title"), (content, 16000, "content"), (source, 500, "source")):
            if not 1 <= len(value) <= maximum:
                raise ValueError(f"{field} must have 1–{maximum} characters.")
        with self._connect() as db:
            if memory_id is None:
                memory_id = uuid4().hex
                db.execute(
                    "INSERT INTO project_memory (workspace, id, title, content, source) VALUES (?, ?, ?, ?, ?)",
                    (scope, memory_id, title, content, source),
                )
            elif db.execute(
                """UPDATE project_memory SET title = ?, content = ?, source = ?, updated_at = unixepoch()
                WHERE workspace = ? AND id = ?""",
                (title, content, source, scope, memory_id),
            ).rowcount == 0:
                raise KeyError(memory_id)
        return memory_id

    def search(self, workspace: str, query: str, limit: int) -> list[dict]:
        scope = self.scope(workspace)
        query = query.strip().casefold()
        if len(query) > 500 or not 1 <= limit <= 20:
            raise ValueError("Use a query of at most 500 characters and a limit of 1–20.")
        with self._connect() as db:
            rows = db.execute(
                """SELECT id, title, content, source, updated_at FROM project_memory
                WHERE workspace = ?
                  AND (? = '' OR instr(casefold(title), ?) > 0 OR instr(casefold(content), ?) > 0)
                ORDER BY updated_at DESC, rowid DESC LIMIT ?""",
                (scope, query, query, query, limit),
            )
            return [dict(row) for row in rows]

    def delete(self, workspace: str, memory_id: str) -> bool:
        scope = self.scope(workspace)
        with self._connect() as db:
            return db.execute(
                "DELETE FROM project_memory WHERE workspace = ? AND id = ?", (scope, memory_id)
            ).rowcount == 1
