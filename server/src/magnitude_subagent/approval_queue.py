"""SQLite-backed fail-closed interactive approval queue for `ask` tool calls."""

from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import time
from typing import Any, Literal
from uuid import uuid4

from .db import connect_db
from .policy_audit import PolicyAuditStore, PolicyDecision

ApprovalDecision = Literal["approve", "deny"]


class ApprovalQueueStore:
    """Persist pending tool-approval requests with fail-closed TTL expiration."""

    def __init__(self, path: Path, *, policy_audit: PolicyAuditStore | None = None) -> None:
        self.path = path
        self._policy_audit = policy_audit
        self._init_schema()

    def _init_schema(self) -> None:
        with closing(connect_db(self.path)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS approval_requests (
                    id TEXT PRIMARY KEY,
                    conversation_id TEXT,
                    tool_name TEXT NOT NULL,
                    args_summary TEXT NOT NULL,
                    status TEXT NOT NULL,
                    reason TEXT,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    decided_at INTEGER
                )
            """)
            db.execute("""
                CREATE INDEX IF NOT EXISTS idx_approval_requests_status_created
                ON approval_requests (status, created_at)
            """)

    @contextmanager
    def _connect(self):
        with closing(connect_db(self.path)) as db, db:
            yield db

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "conversation_id": row["conversation_id"],
            "tool_name": row["tool_name"],
            "args_summary": row["args_summary"],
            "status": row["status"],
            "reason": row["reason"],
            "created_at": row["created_at"],
            "expires_at": row["expires_at"],
            "decided_at": row["decided_at"],
        }

    def _record_audit(
        self,
        *,
        outcome: Literal["allow", "deny"],
        rule: str,
        reason: str,
        tool_name: str,
        conversation_id: str | None,
    ) -> None:
        if self._policy_audit is None:
            return
        ts = datetime.now(timezone.utc).isoformat()
        self._policy_audit.record_safe(
            PolicyDecision(
                decision=outcome,
                rule=rule,
                reason=reason,
                route="approval_queue",
                tool_name=tool_name,
                mode="coding",
                timestamp=ts,
            ),
            conversation_id=conversation_id,
        )

    def request(
        self,
        tool_name: str,
        args_summary: str,
        *,
        conversation_id: str | None = None,
        ttl_seconds: int = 300,
        now: int | None = None,
    ) -> dict[str, Any]:
        cleaned_tool = (tool_name or "").strip() if isinstance(tool_name, str) else ""
        if not cleaned_tool:
            raise ValueError("tool_name must be a non-empty string.")
        if not isinstance(args_summary, str):
            raise ValueError("args_summary must be a string.")
        if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int):
            raise ValueError("ttl_seconds must be an integer.")
        clamped_ttl = max(1, min(ttl_seconds, 3600))
        current_time = int(time.time()) if now is None else int(now)
        expires_at = current_time + clamped_ttl
        conv_id = conversation_id.strip() if isinstance(conversation_id, str) and conversation_id.strip() else None
        request_id = f"appr-{uuid4().hex}"

        with self._connect() as db:
            db.execute(
                """
                INSERT INTO approval_requests
                    (id, conversation_id, tool_name, args_summary, status, reason, created_at, expires_at, decided_at)
                VALUES (?, ?, ?, ?, 'pending', NULL, ?, ?, NULL)
                """,
                (request_id, conv_id, cleaned_tool, args_summary, current_time, expires_at),
            )
            row = db.execute("SELECT * FROM approval_requests WHERE id = ?", (request_id,)).fetchone()
            assert row is not None
            return self._row_to_dict(row)

    def get(self, request_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM approval_requests WHERE id = ?", (request_id,)).fetchone()
            return self._row_to_dict(row) if row is not None else None

    def expire_stale(self, *, now: int | None = None) -> int:
        current_time = int(time.time()) if now is None else int(now)
        with self._connect() as db:
            cur = db.execute(
                """
                UPDATE approval_requests
                SET status = 'expired'
                WHERE status = 'pending' AND expires_at <= ?
                """,
                (current_time,),
            )
            return int(cur.rowcount)

    def list_pending(
        self,
        *,
        conversation_id: str | None = None,
        now: int | None = None,
    ) -> list[dict[str, Any]]:
        current_time = int(time.time()) if now is None else int(now)
        with closing(connect_db(self.path)) as db:
            db.isolation_level = None
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute(
                    """
                    UPDATE approval_requests
                    SET status = 'expired'
                    WHERE status = 'pending' AND expires_at <= ?
                    """,
                    (current_time,),
                )
                if conversation_id:
                    rows = db.execute(
                        """
                        SELECT * FROM approval_requests
                        WHERE status = 'pending' AND conversation_id = ?
                        ORDER BY created_at ASC, rowid ASC
                        """,
                        (conversation_id,),
                    ).fetchall()
                else:
                    rows = db.execute(
                        """
                        SELECT * FROM approval_requests
                        WHERE status = 'pending'
                        ORDER BY created_at ASC, rowid ASC
                        """,
                    ).fetchall()
                db.execute("COMMIT")
                return [self._row_to_dict(row) for row in rows]
            except Exception:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise

    def decide(
        self,
        request_id: str,
        decision: ApprovalDecision,
        *,
        reason: str = "",
        now: int | None = None,
    ) -> dict[str, Any]:
        if decision not in ("approve", "deny"):
            raise ValueError("decision must be 'approve' or 'deny'.")
        current_time = int(time.time()) if now is None else int(now)
        cleaned_reason = reason.strip() if isinstance(reason, str) and reason.strip() else None

        expired_row: dict[str, Any] | None = None
        decided_row: dict[str, Any] | None = None

        with closing(connect_db(self.path)) as db:
            db.isolation_level = None
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute(
                    """
                    UPDATE approval_requests
                    SET status = 'expired'
                    WHERE status = 'pending' AND expires_at <= ?
                    """,
                    (current_time,),
                )
                row = db.execute("SELECT * FROM approval_requests WHERE id = ?", (request_id,)).fetchone()
                if row is None:
                    db.execute("ROLLBACK")
                    raise KeyError(request_id)

                status = row["status"]
                if status == "expired":
                    expired_row = self._row_to_dict(row)
                    db.execute("COMMIT")
                elif status != "pending":
                    db.execute("ROLLBACK")
                    raise ValueError("approval_already_decided")
                else:
                    new_status = "approved" if decision == "approve" else "denied"
                    updated = db.execute(
                        """
                        UPDATE approval_requests
                        SET status = ?, reason = ?, decided_at = ?
                        WHERE id = ? AND status = 'pending'
                        """,
                        (new_status, cleaned_reason, current_time, request_id),
                    )
                    if updated.rowcount != 1:
                        db.execute("ROLLBACK")
                        raise ValueError("approval_already_decided")
                    fresh = db.execute("SELECT * FROM approval_requests WHERE id = ?", (request_id,)).fetchone()
                    assert fresh is not None
                    decided_row = self._row_to_dict(fresh)
                    db.execute("COMMIT")
            except Exception:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise

        if expired_row is not None:
            self._record_audit(
                outcome="deny",
                rule="approval_queue_expired",
                reason=f"Approval request {request_id} expired (fail-closed).",
                tool_name=expired_row["tool_name"],
                conversation_id=expired_row["conversation_id"],
            )
            raise ValueError("approval_expired")

        assert decided_row is not None
        if decided_row["status"] == "approved":
            self._record_audit(
                outcome="allow",
                rule="approval_queue_approved",
                reason=cleaned_reason or f"Approved request {request_id} for {decided_row['tool_name']}.",
                tool_name=decided_row["tool_name"],
                conversation_id=decided_row["conversation_id"],
            )
        else:
            self._record_audit(
                outcome="deny",
                rule="approval_queue_denied",
                reason=cleaned_reason or f"Denied request {request_id} for {decided_row['tool_name']}.",
                tool_name=decided_row["tool_name"],
                conversation_id=decided_row["conversation_id"],
            )
        return decided_row
