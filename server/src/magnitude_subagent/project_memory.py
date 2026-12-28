import math
import os
import re
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

from .db import connect_db


class ProjectMemory:
    """An explicit local memory catalog scoped to canonical workspace paths."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._init_schema()

    def _init_schema(self) -> None:
        with closing(connect_db(self.path)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS project_memory (
                    workspace TEXT NOT NULL,
                    id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    source TEXT NOT NULL,
                    source_conversation_id TEXT,
                    updated_at INTEGER NOT NULL DEFAULT (unixepoch()),
                    PRIMARY KEY (workspace, id)
                )
            """)
            cols = {row["name"] for row in db.execute("PRAGMA table_info(project_memory)")}
            if "source_conversation_id" not in cols:
                db.execute("ALTER TABLE project_memory ADD COLUMN source_conversation_id TEXT")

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
        with closing(connect_db(self.path)) as db, db:
            db.create_function("casefold", 1, str.casefold, deterministic=True)
            yield db

    def save(
        self,
        workspace: str,
        title: str,
        content: str,
        source: str,
        memory_id: str | None = None,
        source_conversation_id: str | None = None,
    ) -> str:
        scope = self.scope(workspace)
        title, content, source = title.strip(), content.strip(), source.strip()
        source_conversation_id = (source_conversation_id or "").strip() or None
        for value, maximum, field in ((title, 200, "title"), (content, 16000, "content"), (source, 500, "source")):
            if not 1 <= len(value) <= maximum:
                raise ValueError(f"{field} must have 1–{maximum} characters.")
        if source_conversation_id is not None and len(source_conversation_id) > 500:
            raise ValueError("source_conversation_id must have at most 500 characters.")
        with self._connect() as db:
            if memory_id is None:
                memory_id = uuid4().hex
                db.execute(
                    """INSERT INTO project_memory (workspace, id, title, content, source, source_conversation_id)
                    VALUES (?, ?, ?, ?, ?, ?)""",
                    (scope, memory_id, title, content, source, source_conversation_id),
                )
            elif db.execute(
                """UPDATE project_memory
                SET title = ?, content = ?, source = ?, source_conversation_id = ?, updated_at = unixepoch()
                WHERE workspace = ? AND id = ?""",
                (title, content, source, source_conversation_id, scope, memory_id),
            ).rowcount == 0:
                raise KeyError(memory_id)
        return memory_id

    @staticmethod
    def _rank_candidates(
        candidates: list[sqlite3.Row], terms: list[str], total_docs: int, limit: int
    ) -> list[dict]:
        """Score workspace-scoped candidates using saturated TF-IDF with title boost."""
        doc_tfs: list[tuple[sqlite3.Row, dict[str, int]]] = []
        df: dict[str, int] = {term: 0 for term in terms}
        for row in candidates:
            title_cf = row["title"].casefold()
            content_cf = row["content"].casefold()
            term_weights: dict[str, int] = {}
            for term in terms:
                tf = 2 * title_cf.count(term) + content_cf.count(term)
                if tf > 0:
                    term_weights[term] = tf
                    df[term] += 1
            doc_tfs.append((row, term_weights))

        idf = {
            term: math.log(1.0 + (total_docs - count + 0.5) / (count + 0.5))
            for term, count in df.items()
            if count > 0
        }
        scored = []
        for row, term_weights in doc_tfs:
            score = sum(
                idf[term] * ((2.2 * tf) / (1.2 + tf))
                for term, tf in term_weights.items()
            )
            record = dict(row)
            rowid = record.pop("_rowid")
            scored.append((score, record["updated_at"], rowid, record))
        scored.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        return [item[3] for item in scored[:limit]]

    def search(self, workspace: str, query: str, limit: int, *, ranked: bool = False) -> list[dict]:
        scope = self.scope(workspace)
        query = query.strip().casefold()
        if len(query) > 500 or not 1 <= limit <= 20:
            raise ValueError("Use a query of at most 500 characters and a limit of 1–20.")
        terms = list(dict.fromkeys(re.findall(r"[^\W_]+", query)))[:16] if ranked else []
        with self._connect() as db:
            if terms:
                total_docs = db.execute(
                    "SELECT COUNT(*) FROM project_memory WHERE workspace = ?", (scope,)
                ).fetchone()[0]
                # The SQL fragment contains only placeholders, one for each bounded term.
                values = ", ".join("(?)" for _ in terms)
                candidates = list(db.execute(
                    f"""WITH terms(term) AS (VALUES {values})
                    SELECT m.rowid AS _rowid, m.id, m.title, m.content, m.source,
                           m.source_conversation_id, m.updated_at
                    FROM project_memory AS m
                    JOIN terms ON instr(casefold(m.title), term) > 0
                               OR instr(casefold(m.content), term) > 0
                    WHERE m.workspace = ?
                    GROUP BY m.rowid""",
                    (*terms, scope),
                ))
                return self._rank_candidates(candidates, terms, total_docs, limit)
            rows = db.execute(
                """SELECT id, title, content, source, source_conversation_id, updated_at
                FROM project_memory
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
