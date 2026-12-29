"""Bounded SQLite-backed turn checkpoints and fail-closed workspace file rewind."""

from __future__ import annotations

import hashlib
import os
import sqlite3
import stat
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from .db import connect_db, write_text_atomic
from .policy_audit import PolicyAuditStore, PolicyDecision
from .secret_paths import detect_secret_access
from .staged_changes import StagedChangeStore

MAX_CHECKPOINT_FILE_BYTES = 2_000_000
MAX_TOTAL_CHECKPOINT_CHARS = 64_000_000
_MAX_PATHS_PER_CHECKPOINT = 100


class CheckpointStore:
    """Persist bounded pre-turn file snapshots and safely rewind workspace mutations."""

    def __init__(
        self,
        path: Path,
        *,
        policy_audit: PolicyAuditStore | None = None,
        max_file_bytes: int = MAX_CHECKPOINT_FILE_BYTES,
        max_total_chars: int = MAX_TOTAL_CHECKPOINT_CHARS,
    ) -> None:
        if isinstance(max_file_bytes, bool) or not isinstance(max_file_bytes, int) or max_file_bytes < 1:
            raise ValueError("max_file_bytes must be a positive integer.")
        if isinstance(max_total_chars, bool) or not isinstance(max_total_chars, int) or max_total_chars < 1:
            raise ValueError("max_total_chars must be a positive integer.")
        self.path = path
        self._policy_audit = policy_audit
        self._max_file_bytes = max_file_bytes
        self._max_total_chars = max_total_chars
        self._init_schema()

    def _init_schema(self) -> None:
        with closing(connect_db(self.path)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS checkpoints (
                    id TEXT PRIMARY KEY,
                    workspace TEXT NOT NULL,
                    conversation_id TEXT,
                    label TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS checkpoint_entries (
                    checkpoint_id TEXT NOT NULL,
                    rel_path TEXT NOT NULL,
                    state_kind TEXT NOT NULL,
                    content TEXT,
                    unkept_reason TEXT,
                    sha256_before TEXT,
                    PRIMARY KEY (checkpoint_id, rel_path)
                )
            """)
            db.execute("""
                CREATE INDEX IF NOT EXISTS idx_checkpoints_ws_created
                ON checkpoints (workspace, created_at)
            """)

    @contextmanager
    def _connect(self):
        with closing(connect_db(self.path)) as db, db:
            yield db

    @staticmethod
    def _normalize_conversation_id(conversation_id: str | None) -> str | None:
        if conversation_id is None:
            return None
        if not isinstance(conversation_id, str):
            raise ValueError("conversation_id must be a string or None.")
        cleaned = conversation_id.strip()
        return cleaned or None

    @staticmethod
    def _check_secret_path(rel_path: str, canonical_rel: str, target: Path) -> None:
        hit = detect_secret_access(
            "read_file",
            {"rel_path": rel_path, "canonical_rel": canonical_rel, "target": str(target)},
        )
        if hit is not None:
            raise ValueError(f"secret_path: Access to {hit.path!r} is blocked ({hit.reason}).")

    @staticmethod
    def _reject_directory(target: Path) -> None:
        try:
            st = os.lstat(target)
        except FileNotFoundError:
            return
        if stat.S_ISDIR(st.st_mode):
            raise ValueError("Target path must be a file, not a directory.")

    def _snapshot_file(self, target: Path) -> tuple[str, str | None, str | None, str | None]:
        """Snapshot a validated workspace file as (state_kind, content, unkept_reason, sha256_before)."""
        StagedChangeStore._reject_reparse_or_symlink(target, "Target path")
        if not target.exists():
            return "missing", None, None, None
        st = os.lstat(target)
        StagedChangeStore._reject_reparse_or_symlink(target, "Target path")
        if stat.S_ISDIR(st.st_mode):
            raise ValueError("Target path must be a file, not a directory.")
        if st.st_size > self._max_file_bytes:
            return "unkept", None, "too_big", None
        raw = target.read_bytes()
        if len(raw) > self._max_file_bytes:
            return "unkept", None, "too_big", None
        digest = hashlib.sha256(raw).hexdigest()
        if b"\x00" in raw:
            return "unkept", None, "binary", digest
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return "unkept", None, "binary", digest
        return "text", text, None, digest

    def create_checkpoint(
        self,
        workspace: str,
        rel_paths: list[str],
        *,
        conversation_id: str | None = None,
        label: str = "",
    ) -> dict[str, Any]:
        """Snapshot 1..100 workspace paths and prune oldest checkpoints FIFO if char cap is exceeded."""
        if not isinstance(rel_paths, list) or not 1 <= len(rel_paths) <= _MAX_PATHS_PER_CHECKPOINT:
            raise ValueError(f"rel_paths must contain between 1 and {_MAX_PATHS_PER_CHECKPOINT} relative paths.")
        if not isinstance(label, str):
            raise ValueError("label must be a string.")
        norm_conv = self._normalize_conversation_id(conversation_id)
        norm_label = label.strip()[:200]
        resolved_ws = StagedChangeStore._resolve_workspace(workspace)
        scope = os.path.normcase(str(resolved_ws))

        seen_paths: set[str] = set()
        snapshots: list[dict[str, Any]] = []
        for raw_rel in rel_paths:
            if not isinstance(raw_rel, str):
                raise ValueError("Each path in rel_paths must be a string.")
            target, canonical_rel = StagedChangeStore._resolve_target(resolved_ws, raw_rel)
            self._check_secret_path(raw_rel, canonical_rel, target)
            if canonical_rel in seen_paths:
                continue
            seen_paths.add(canonical_rel)
            state_kind, content, unkept_reason, sha256_before = self._snapshot_file(target)
            snapshots.append(
                {
                    "rel_path": canonical_rel,
                    "state_kind": state_kind,
                    "content": content,
                    "unkept_reason": unkept_reason,
                    "sha256_before": sha256_before,
                }
            )

        checkpoint_id = uuid4().hex
        created_at = int(time.time())
        pruned_ids: list[str] = []

        with closing(connect_db(self.path)) as db:
            db.isolation_level = None
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute(
                    """
                    INSERT INTO checkpoints (id, workspace, conversation_id, label, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (checkpoint_id, scope, norm_conv, norm_label, created_at),
                )
                db.executemany(
                    """
                    INSERT INTO checkpoint_entries
                        (checkpoint_id, rel_path, state_kind, content, unkept_reason, sha256_before)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            checkpoint_id,
                            entry["rel_path"],
                            entry["state_kind"],
                            entry["content"],
                            entry["unkept_reason"],
                            entry["sha256_before"],
                        )
                        for entry in snapshots
                    ],
                )

                while True:
                    row = db.execute(
                        "SELECT COALESCE(SUM(LENGTH(content)), 0) AS total_chars "
                        "FROM checkpoint_entries WHERE content IS NOT NULL"
                    ).fetchone()
                    total_chars = int(row["total_chars"]) if row is not None else 0
                    if total_chars <= self._max_total_chars:
                        break
                    oldest = db.execute(
                        """
                        SELECT id FROM checkpoints
                        WHERE id != ?
                        ORDER BY created_at ASC, rowid ASC
                        LIMIT 1
                        """,
                        (checkpoint_id,),
                    ).fetchone()
                    if oldest is None:
                        break
                    old_id = str(oldest["id"])
                    db.execute("DELETE FROM checkpoint_entries WHERE checkpoint_id = ?", (old_id,))
                    db.execute("DELETE FROM checkpoints WHERE id = ?", (old_id,))
                    pruned_ids.append(old_id)

                db.execute("COMMIT")
            except Exception:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise

        text_count = sum(1 for e in snapshots if e["state_kind"] == "text")
        missing_count = sum(1 for e in snapshots if e["state_kind"] == "missing")
        unkept_count = sum(1 for e in snapshots if e["state_kind"] == "unkept")
        return {
            "id": checkpoint_id,
            "workspace": scope,
            "conversation_id": norm_conv,
            "label": norm_label,
            "created_at": created_at,
            "entry_count": len(snapshots),
            "text_count": text_count,
            "missing_count": missing_count,
            "unkept_count": unkept_count,
            "pruned_checkpoints": pruned_ids,
            "entries": [
                {
                    "rel_path": e["rel_path"],
                    "state_kind": e["state_kind"],
                    "unkept_reason": e["unkept_reason"],
                    "sha256_before": e["sha256_before"],
                }
                for e in snapshots
            ],
        }

    def list_checkpoints(
        self,
        workspace: str,
        *,
        conversation_id: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """List newest-first checkpoint summaries with per-state entry counts."""
        resolved_ws = StagedChangeStore._resolve_workspace(workspace)
        scope = os.path.normcase(str(resolved_ws))
        norm_conv = self._normalize_conversation_id(conversation_id)
        clamped = max(1, min(int(limit), 100))

        clauses = ["c.workspace = ?"]
        params: list[Any] = [scope]
        if norm_conv is not None:
            clauses.append("c.conversation_id = ?")
            params.append(norm_conv)
        params.append(clamped)
        where = " AND ".join(clauses)

        with self._connect() as db:
            rows = db.execute(
                f"""
                SELECT
                    c.id,
                    c.workspace,
                    c.conversation_id,
                    c.label,
                    c.created_at,
                    COUNT(e.rel_path) AS entry_count,
                    COALESCE(SUM(CASE WHEN e.state_kind = 'text' THEN 1 ELSE 0 END), 0) AS text_count,
                    COALESCE(SUM(CASE WHEN e.state_kind = 'missing' THEN 1 ELSE 0 END), 0) AS missing_count,
                    COALESCE(SUM(CASE WHEN e.state_kind = 'unkept' THEN 1 ELSE 0 END), 0) AS unkept_count
                FROM checkpoints c
                LEFT JOIN checkpoint_entries e ON e.checkpoint_id = c.id
                WHERE {where}
                GROUP BY c.id
                ORDER BY c.created_at DESC, c.rowid DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
            return [
                {
                    "id": row["id"],
                    "workspace": row["workspace"],
                    "conversation_id": row["conversation_id"],
                    "label": row["label"],
                    "created_at": row["created_at"],
                    "entry_count": int(row["entry_count"]),
                    "text_count": int(row["text_count"]),
                    "missing_count": int(row["missing_count"]),
                    "unkept_count": int(row["unkept_count"]),
                }
                for row in rows
            ]

    @staticmethod
    def _load_rewind_scope(
        db: sqlite3.Connection,
        checkpoint_id: str,
    ) -> tuple[sqlite3.Row, list[str], dict[str, sqlite3.Row]]:
        target_cp = db.execute(
            "SELECT rowid, id, workspace, conversation_id, label, created_at FROM checkpoints WHERE id = ?",
            (checkpoint_id,),
        ).fetchone()
        if target_cp is None:
            raise KeyError(checkpoint_id)

        ws_scope = target_cp["workspace"]
        conv_id = target_cp["conversation_id"]
        created_at = target_cp["created_at"]
        cp_rowid = target_cp["rowid"]

        if conv_id is not None:
            cp_rows = db.execute(
                """
                SELECT rowid, id FROM checkpoints
                WHERE workspace = ? AND conversation_id = ?
                  AND (created_at > ? OR (created_at = ? AND rowid >= ?))
                ORDER BY created_at ASC, rowid ASC
                """,
                (ws_scope, conv_id, created_at, created_at, cp_rowid),
            ).fetchall()
        else:
            cp_rows = db.execute(
                """
                SELECT rowid, id FROM checkpoints
                WHERE workspace = ? AND conversation_id IS NULL
                  AND (created_at > ? OR (created_at = ? AND rowid >= ?))
                ORDER BY created_at ASC, rowid ASC
                """,
                (ws_scope, created_at, created_at, cp_rowid),
            ).fetchall()

        matched_ids = [str(row["id"]) for row in cp_rows]
        placeholders = ",".join("?" for _ in matched_ids)
        entry_rows = db.execute(
            f"""
            SELECT e.checkpoint_id, e.rel_path, e.state_kind, e.content, e.unkept_reason, e.sha256_before
            FROM checkpoint_entries e
            JOIN checkpoints c ON c.id = e.checkpoint_id
            WHERE e.checkpoint_id IN ({placeholders})
            ORDER BY c.created_at ASC, c.rowid ASC, e.rel_path ASC
            """,
            tuple(matched_ids),
        ).fetchall()

        earliest_by_path: dict[str, sqlite3.Row] = {}
        for entry in entry_rows:
            rel_path = str(entry["rel_path"])
            if rel_path not in earliest_by_path:
                earliest_by_path[rel_path] = entry
        return target_cp, matched_ids, earliest_by_path

    def rewind(self, checkpoint_id: str, *, dry_run: bool = False) -> dict[str, Any]:
        """Rewind workspace files to their earliest pre-state at or after `checkpoint_id`."""
        if dry_run:
            with self._connect() as db:
                target_cp, matched_ids, earliest_by_path = self._load_rewind_scope(db, checkpoint_id)
            restored = sorted(p for p, e in earliest_by_path.items() if e["state_kind"] == "text")
            deleted = sorted(p for p, e in earliest_by_path.items() if e["state_kind"] == "missing")
            skipped = [
                {"rel_path": p, "reason": e["unkept_reason"]}
                for p, e in sorted(earliest_by_path.items())
                if e["state_kind"] == "unkept"
            ]
            return {
                "checkpoint_id": checkpoint_id,
                "workspace": target_cp["workspace"],
                "conversation_id": target_cp["conversation_id"],
                "dry_run": True,
                "rewound_checkpoints": matched_ids,
                "restored": restored,
                "deleted": deleted,
                "skipped": skipped,
            }

        with closing(connect_db(self.path)) as db:
            db.isolation_level = None
            db.execute("BEGIN IMMEDIATE")
            try:
                target_cp, matched_ids, earliest_by_path = self._load_rewind_scope(db, checkpoint_id)
                resolved_ws = StagedChangeStore._resolve_workspace(target_cp["workspace"])

                # Pre-validate every non-unkept target before mutating any file on disk (fail-closed).
                for rel_path, entry in sorted(earliest_by_path.items()):
                    if entry["state_kind"] == "unkept":
                        continue
                    target_path, canonical_rel = StagedChangeStore._resolve_target(resolved_ws, rel_path)
                    self._reject_directory(target_path)
                    self._check_secret_path(rel_path, canonical_rel, target_path)

                restored: list[str] = []
                deleted: list[str] = []
                skipped: list[dict[str, Any]] = []

                for rel_path, entry in sorted(earliest_by_path.items()):
                    state_kind = str(entry["state_kind"])
                    if state_kind == "unkept":
                        skipped.append({"rel_path": rel_path, "reason": entry["unkept_reason"]})
                        continue
                    target_path, canonical_rel = StagedChangeStore._resolve_target(resolved_ws, rel_path)
                    self._reject_directory(target_path)
                    self._check_secret_path(rel_path, canonical_rel, target_path)
                    if state_kind == "text":
                        write_text_atomic(target_path, str(entry["content"]))
                        restored.append(rel_path)
                    elif state_kind == "missing":
                        if target_path.exists():
                            target_path.unlink()
                            deleted.append(rel_path)

                placeholders = ",".join("?" for _ in matched_ids)
                db.execute(
                    f"DELETE FROM checkpoint_entries WHERE checkpoint_id IN ({placeholders})",
                    tuple(matched_ids),
                )
                db.execute(
                    f"DELETE FROM checkpoints WHERE id IN ({placeholders})",
                    tuple(matched_ids),
                )
                db.execute("COMMIT")
            except Exception:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise

        if self._policy_audit is not None:
            ts = datetime.now(timezone.utc).isoformat()
            self._policy_audit.record_safe(
                PolicyDecision(
                    "allow",
                    "checkpoint_rewind",
                    f"Rewound checkpoint {checkpoint_id} ({len(restored)} restored, {len(deleted)} deleted, {len(skipped)} skipped).",
                    "mcp",
                    "magnitude_rewind_checkpoint",
                    "coding",
                    ts,
                ),
                conversation_id=target_cp["conversation_id"],
            )

        return {
            "checkpoint_id": checkpoint_id,
            "workspace": target_cp["workspace"],
            "conversation_id": target_cp["conversation_id"],
            "dry_run": False,
            "rewound_checkpoints": matched_ids,
            "restored": restored,
            "deleted": deleted,
            "skipped": skipped,
        }
