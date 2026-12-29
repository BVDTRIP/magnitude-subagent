"""Shared tool policy decision contract and minimal durable audit trail."""

from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import logging
from pathlib import Path
import sqlite3
from typing import Any, Literal

from .agent_runner import AgentMode, is_destructive_command
from .db import connect_db
from .secret_paths import detect_secret_access

PolicyOutcome = Literal["allow", "deny"]
PermissionLevel = Literal["allow", "ask", "deny"]

CODEMODE_READONLY_TOOLS = frozenset({
    "magnitude_search_capabilities",
    "magnitude_get_capability_details",
    "magnitude_orchestrate_turn",
    "search_capabilities",
    "get_capability_details",
    "get_execution_status",
})
CODEMODE_MUTATING_TOOLS = frozenset({
    "magnitude_execute_capability",
    "execute",
})

_WRITE_TOOLS = frozenset({"write_file", "create_file", "edit_file", "replace_file_content", "multi_replace_file_content", "delete_file"})
_READ_TOOLS = frozenset({"read_file", "list_dir", "list_directory", "search_directory", "find_file", "find_by_name", "grep_search", "view_file", "view_file_outline", "view_code_item"}) | CODEMODE_READONLY_TOOLS
_WORKFLOW_CHAIN_TOOLS = frozenset({
    "repo_map",
    "parse_test_output",
    "search_sessions",
    "search_project_memory",
    "ast_preview",
    "rtk_filter",
    "codemode_search",
})
_WEB_TOOLS = frozenset({"search_web", "read_url_content", "fetch_url"})
_SHELL_TOOLS = frozenset({"run_command"})
_KNOWN_TOOLS = _SHELL_TOOLS | _WEB_TOOLS | _WRITE_TOOLS | _READ_TOOLS | CODEMODE_MUTATING_TOOLS


@dataclass(frozen=True)
class PolicyDecision:
    """Normalized decision returned by the shared invocation policy contract."""

    decision: PolicyOutcome
    rule: str
    reason: str
    route: str
    tool_name: str
    mode: str
    timestamp: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


def evaluate_tool_policy(
    tool_name: str,
    args: dict[str, Any] | None = None,
    *,
    mode: AgentMode,
    allow_shell: bool = False,
    allow_web: bool = False,
    route: str = "sdk_tool",
) -> PolicyDecision:
    """Evaluate a tool invocation against Magnitude's shared mode and safety policy.

    Returns a deterministic `PolicyDecision` without executing the tool or causing
    any side effects.
    """
    ts = datetime.now(timezone.utc).isoformat()
    tool = (tool_name or "").strip()
    tool_args = args if isinstance(args, dict) else {}

    hit = detect_secret_access(tool, tool_args)
    if hit is not None:
        return PolicyDecision(
            "deny",
            "deny_secret_path",
            f"Access to {hit.path!r} is blocked ({hit.reason}).",
            route,
            tool,
            mode,
            ts,
        )

    if tool in _SHELL_TOOLS:
        if not (mode == "coding" and allow_shell):
            return PolicyDecision("deny", "deny_shell_disabled", "Shell execution is disabled for this mode.", route, tool, mode, ts)
        if is_destructive_command(tool_args):
            return PolicyDecision("deny", "deny_destructive_shell", "Command matched the destructive shell denylist.", route, tool, mode, ts)
        return PolicyDecision("allow", "allow_shell_sandbox", "Shell execution permitted under coding sandbox.", route, tool, mode, ts)

    if tool in _WEB_TOOLS:
        if not allow_web:
            return PolicyDecision("deny", "deny_web_disabled", "Web tools are disabled for this run.", route, tool, mode, ts)
        return PolicyDecision("allow", "allow_web_enabled", "Web tool permitted.", route, tool, mode, ts)

    if mode == "chat" and (
        route == "workflow_chain"
        or tool in _WRITE_TOOLS
        or tool in _READ_TOOLS
        or tool in CODEMODE_MUTATING_TOOLS
        or tool in _WORKFLOW_CHAIN_TOOLS
    ):
        return PolicyDecision("deny", "deny_chat_mode", "Workspace and workflow tools are disabled in chat mode.", route, tool, mode, ts)

    if mode == "readonly" and (tool in _WRITE_TOOLS or tool in CODEMODE_MUTATING_TOOLS):
        return PolicyDecision("deny", "deny_readonly_mode", "Write tools are disabled in readonly mode.", route, tool, mode, ts)

    if route == "sdk_tool" and tool not in _KNOWN_TOOLS:
        if mode in ("chat", "readonly"):
            return PolicyDecision(
                "deny",
                "deny_unknown_tool",
                "Unknown SDK tools are disabled in chat and readonly modes.",
                route,
                tool,
                mode,
                ts,
            )
        return PolicyDecision(
            "allow",
            "allow_unknown_coding_tool",
            "Unknown SDK tool permitted in coding mode with approval required.",
            route,
            tool,
            mode,
            ts,
        )

    return PolicyDecision("allow", "allow_mode_cap", "Tool permitted by active mode policy.", route, tool, mode, ts)


def resolve_permission_level(
    tool_name: str,
    args_or_decision: dict[str, Any] | PolicyDecision | None = None,
    *,
    mode: AgentMode | None = None,
    allow_shell: bool = False,
    allow_web: bool = False,
) -> PermissionLevel:
    """Resolve a three-level (`allow`/`ask`/`deny`) permission level for a tool call."""
    if isinstance(args_or_decision, PolicyDecision):
        decision = args_or_decision
    else:
        if mode is None:
            raise TypeError("resolve_permission_level() missing required keyword-only argument: 'mode'")
        decision = evaluate_tool_policy(
            tool_name,
            args_or_decision,
            mode=mode,
            allow_shell=allow_shell,
            allow_web=allow_web,
        )
    if decision.decision == "deny":
        return "deny"
    if (
        decision.tool_name in _WRITE_TOOLS
        or decision.tool_name in CODEMODE_MUTATING_TOOLS
        or decision.tool_name in _SHELL_TOOLS
        or decision.rule == "allow_unknown_coding_tool"
        or decision.reason == "allow_unknown_coding_tool"
    ):
        return "ask"
    return "allow"


class PolicyAuditStore:
    """Minimal durable SQLite audit trail for tool policy decisions."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._init_schema()

    def _init_schema(self) -> None:
        with closing(connect_db(self.path)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS policy_audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT,
                    route TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    rule TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    timestamp TEXT NOT NULL
                )
            """)

    @contextmanager
    def _connect(self):
        with closing(connect_db(self.path)) as db, db:
            yield db

    def record(self, decision: PolicyDecision, conversation_id: str | None = None) -> dict[str, Any]:
        with self._connect() as db:
            cur = db.execute(
                """
                INSERT INTO policy_audit
                    (conversation_id, route, tool_name, mode, decision, rule, reason, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    conversation_id,
                    decision.route,
                    decision.tool_name,
                    decision.mode,
                    decision.decision,
                    decision.rule,
                    decision.reason,
                    decision.timestamp,
                ),
            )
            return {
                "id": cur.lastrowid,
                "conversation_id": conversation_id,
                **decision.to_dict(),
            }

    def record_safe(self, decision: PolicyDecision, conversation_id: str | None = None) -> dict[str, Any] | None:
        try:
            return self.record(decision, conversation_id=conversation_id)
        except sqlite3.Error as exc:
            logging.getLogger(__name__).warning("Policy audit write skipped: %s", exc)
            return None

    def list_events(
        self,
        *,
        conversation_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        clamped = max(1, min(int(limit), 200))
        with self._connect() as db:
            if conversation_id:
                rows = db.execute(
                    """
                    SELECT id, conversation_id, route, tool_name, mode, decision, rule, reason, timestamp
                    FROM policy_audit
                    WHERE conversation_id = ?
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (conversation_id, clamped),
                ).fetchall()
            else:
                rows = db.execute(
                    """
                    SELECT id, conversation_id, route, tool_name, mode, decision, rule, reason, timestamp
                    FROM policy_audit
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (clamped,),
                ).fetchall()
            return [dict(row) for row in rows]
