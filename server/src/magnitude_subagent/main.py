"""MCP Stdio server exposing local Magnitude models as Antigravity subagents."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import sys
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from mcp.server.mcpserver import MCPServer

from magnitude_subagent.agent_runner import (
    AgentMode,
    AgentProfile,
    AgentRunRequest,
    AgentRunResult,
    LocalOpenAIAgentConfig,
    OutputMode,
    SessionStore,
    build_agent_config,
    run_agent_turn,
)
from magnitude_subagent.approval_queue import ApprovalQueueStore
from magnitude_subagent.ast_preview import AstPreviewError, search_python
from magnitude_subagent.capability_orchestrator import format_capability_brief, orchestrate_agent_turn
from magnitude_subagent.checkpoints import CheckpointStore
from magnitude_subagent.codemode_client import CodemodeClient, CodemodeError
from magnitude_subagent.context_compaction import compact_turns
from magnitude_subagent.rtk_filter import RtkFilterError, filter_output
from magnitude_subagent.harness_profiles import get_active_harness_profile
from magnitude_subagent.integrations import integration_inventory
from magnitude_subagent.magnitude_client import MagnitudeClient, MagnitudeError
from magnitude_subagent.personas import PERSONAS, PersonaStore, resolve_persona_instructions
from magnitude_subagent.policy_audit import (
    PolicyAuditStore,
    PolicyDecision,
    evaluate_tool_policy,
    resolve_permission_level,
)
from magnitude_subagent.project_memory import ProjectMemory
from magnitude_subagent.project_rules import LoadedRuleFile, load_workspace_rules
from magnitude_subagent.repo_map import build_repo_map, render_repo_map_section
from magnitude_subagent.search_providers import search_provider_catalog
from magnitude_subagent.staged_changes import StagedChangeStore
from magnitude_subagent.session_export import (
    export_bundle,
    export_transcript,
    parse_transcripts,
    transcript_fingerprint,
)
from magnitude_subagent.structured_output import MAX_SUMMARY_CHARS, InvalidStructuredOutput, parse_json_summary
from magnitude_subagent.task_manager import TaskManager
from magnitude_subagent.test_runner_parser import detect_runner_from_files, parse_test_output, sniff_runner
from magnitude_subagent.workflow_chains import WorkflowChainStore, execute_workflow_chain
from magnitude_subagent.workflow_presets import WorkflowPresetStore


def _persona_catalog() -> list[dict[str, str]]:
    return [
        {"id": key, "name": name, "instructions": instructions}
        for key, (name, instructions) in PERSONAS.items()
    ]


APP_URI = "ui://magnitude-subagent/chat.html"
INLINE_UI_META: dict[str, Any] = {"ui": {"resourceUri": APP_URI}}
PANE_UI_META: dict[str, Any] = {
    "ui": {"resourceUri": APP_URI},
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "Magnitude Chat"},
            {"type": "global", "title": "Magnitude Chat"},
        ]
    },
}
APP_ONLY_META: dict[str, Any] = {"ui": {"visibility": ["app"]}}
_DEFAULT_UI_HTML_PATH = Path(__file__).parent / "ui" / "chat.html"


def _load_ui_html() -> str:
    override = os.environ.get("MAGNITUDE_APP_HTML")
    path = Path(override) if override else _DEFAULT_UI_HTML_PATH
    if path.is_file():
        return path.read_text(encoding="utf-8")
    return "<!doctype html><html><body><p>Magnitude Chat UI not built yet.</p></body></html>"


def _error_payload(code: str, detail: str, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"status": "error", "error": code, "detail": detail}
    payload.update(extra)
    return payload


def create_server(
    magnitude_client: MagnitudeClient | None = None,
    task_manager: TaskManager | None = None,
    session_store: SessionStore | None = None,
    runner: Callable[[AgentRunRequest], Awaitable[AgentRunResult]] | None = None,
    codemode_client: CodemodeClient | None = None,
) -> MCPServer:
    """Create and configure the `magnitude-subagent` MCP server."""
    client = magnitude_client or MagnitudeClient()
    tm = task_manager or TaskManager()
    store = session_store or SessionStore()
    memory = ProjectMemory(store.save_dir / "project-memory.sqlite3")
    persona_store = PersonaStore(store.save_dir / "personas.sqlite3")
    policy_audit = PolicyAuditStore(store.save_dir / "policy-audit.sqlite3")
    approval_queue = ApprovalQueueStore(store.save_dir / "approval-queue.sqlite3", policy_audit=policy_audit)
    staged_changes = StagedChangeStore(store.save_dir / "staged-changes.sqlite3")
    checkpoints = CheckpointStore(store.save_dir / "checkpoints.sqlite3", policy_audit=policy_audit)
    workflow_chains = WorkflowChainStore(store.save_dir / "workflow-chains.sqlite3")
    workflow_presets = WorkflowPresetStore(store.save_dir / "workflow-presets.sqlite3")
    try:
        workflow_presets.seed_builtin_presets()
    except sqlite3.Error as exc:
        logging.getLogger(__name__).warning("Failed to seed built-in workflow presets: %s", exc)

    def _get_codemode_client() -> CodemodeClient:
        return codemode_client if codemode_client is not None else CodemodeClient()

    async def _default_runner(
        req: AgentRunRequest,
        on_progress: Any = None,
        *,
        agent_config: LocalOpenAIAgentConfig | None = None,
    ) -> AgentRunResult:
        return await run_agent_turn(
            req,
            store,
            on_progress=on_progress,
            policy_audit=policy_audit,
            agent_config=agent_config,
        )

    def _validate_wait_seconds(value: int, *, maximum: int = 300) -> dict[str, Any] | None:
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= maximum:
            return _error_payload("invalid_request", f"wait_seconds must be 0..{maximum}")
        return None

    async def _summary_runner(req: AgentRunRequest) -> AgentRunResult:
        started = time.monotonic()
        instruction = (
            'Return only one JSON object with the key "summary" and '
            f'a nonblank string of at most {MAX_SUMMARY_CHARS} characters.'
        )
        if req.system_instructions:
            instruction = f"{req.system_instructions}\n\n{instruction}"
        sampling_kwargs: dict[str, Any] = {}
        if req.temperature is not None:
            sampling_kwargs["temperature"] = req.temperature
        if req.top_p is not None:
            sampling_kwargs["top_p"] = req.top_p
        if req.constrain_summary:
            from magnitude_subagent.guidance_validation import validate_json_summary

            text = await client.complete_text(
                req.model, req.prompt, instruction, constrain_summary=True, **sampling_kwargs
            )
            if validate_json_summary(text).get("valid") is not True:
                raise InvalidStructuredOutput()
        else:
            text = await client.complete_text(req.model, req.prompt, instruction, **sampling_kwargs)
        output, repaired = parse_json_summary(text)
        return AgentRunResult(
            conversation_id="", model=req.model, text=text,
            elapsed_seconds=round(time.monotonic() - started, 3),
            structured_output=output, json_repaired=repaired,
        )

    def _runner_with_config(agent_config: LocalOpenAIAgentConfig | None) -> Callable[..., Awaitable[AgentRunResult]]:
        if runner is not None:
            return runner

        async def _configured_runner(req: AgentRunRequest, on_progress: Any = None) -> AgentRunResult:
            return await _default_runner(req, on_progress=on_progress, agent_config=agent_config)

        return _configured_runner

    @asynccontextmanager
    async def _lifespan(_server: MCPServer) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await tm.shutdown_all()

    server = MCPServer("magnitude-subagent", lifespan=_lifespan)

    @server.resource(
        APP_URI,
        name="Magnitude Subagent Chat",
        mime_type="text/html;profile=mcp-app",
        meta={"ui": {"prefersBorder": False}},
    )
    def magnitude_chat_app_html() -> str:
        """Interactive MCP App UI for viewing and continuing Magnitude subagent chats."""
        return _load_ui_html()

    @server.tool(title="Validate inline JSON summary")
    async def magnitude_validate_json_summary(candidate: str) -> dict[str, str | bool]:
        """Match inline text against the fixed JSON summary grammar without repair, tools, or inference."""
        from magnitude_subagent.guidance_validation import validate_json_summary

        return validate_json_summary(candidate)

    @server.tool(title="Filter supplied command output with RTK")
    async def magnitude_rtk_filter(output: str, filter_name: str) -> dict[str, Any]:
        """Filter caller-supplied complete UTF-8 output with bundled RTK; execute no caller commands or paths."""
        try:
            return filter_output(output, filter_name)
        except RtkFilterError as exc:
            return _error_payload(exc.code, str(exc))

    @server.tool()
    async def magnitude_parse_test_output(
        output: str,
        runner: str = "auto",
        exit_code: int | None = None,
        workspace: str | None = None,
    ) -> dict[str, Any]:
        """Parse raw test runner output (pytest/vitest/jest/cargo/node) into structured counts and failure names."""
        resolved_ws: Path | None = None
        if workspace is not None:
            try:
                resolved_ws = StagedChangeStore._resolve_workspace(workspace)
            except ValueError as exc:
                return _error_payload("invalid_workspace", str(exc))

        effective_runner = runner
        if (runner or "auto").strip().lower() == "auto" and resolved_ws is not None:
            if sniff_runner(output) == "unknown":
                try:
                    top_names = [entry.name for entry in resolved_ws.iterdir()]
                except OSError:
                    top_names = []
                detected = detect_runner_from_files(top_names)
                if detected != "unknown":
                    effective_runner = detected

        return {"status": "ok", **parse_test_output(output, runner=effective_runner, exit_code=exit_code)}

    @server.tool(title="Preview inline Python AST edits")
    async def magnitude_ast_preview(
        source: str, pattern: str, replacement: str | None = None,
    ) -> dict[str, Any]:
        """Search supplied Python source text and optionally preview a literal replacement. No files are read or written."""
        try:
            return {"status": "ok", **search_python(source, pattern, replacement)}
        except AstPreviewError as exc:
            return _error_payload(exc.code, str(exc))

    @server.tool()
    async def magnitude_repo_map(
        workspace: str,
        query: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Build a ranked repository import map and compact rendered overview for an absolute workspace."""
        clamped_limit = max(1, min(int(limit), 100))
        try:
            res = build_repo_map(workspace, query=query, limit=clamped_limit)
        except ValueError as exc:
            return _error_payload("invalid_workspace", str(exc))
        return {"status": "ok", **res, "rendered": render_repo_map_section(res)}

    def _serialize_rule_file(rf: LoadedRuleFile | None) -> dict[str, Any] | None:
        if rf is None:
            return None
        return {
            "name": rf.name,
            "text": rf.text,
            "truncated": rf.truncated,
            "warnings": list(rf.warnings),
        }

    @server.tool()
    async def magnitude_inspect_project_rules(workspace: str) -> dict[str, Any]:
        """Inspect and scan workspace AGENTS.md/CLAUDE.md and .lurules for invisible Unicode and prompt injection."""
        try:
            loaded = load_workspace_rules(workspace)
        except ValueError as exc:
            return _error_payload("invalid_workspace", str(exc))
        return {
            "status": "ok",
            "project_file": _serialize_rule_file(loaded["project_file"]),
            "lurules": _serialize_rule_file(loaded["lurules"]),
            "rendered": loaded["rendered"],
        }

    @server.tool()
    async def magnitude_compact_context(
        conversation_id: str,
        keep_recent: int = 4,
        max_chars: int = 8000,
    ) -> dict[str, Any]:
        """Summarize older saved conversation turns while keeping the most recent turns intact."""
        try:
            meta = store.load_metadata(conversation_id)
        except (json.JSONDecodeError, OSError):
            return _error_payload("corrupt_session", "The saved conversation metadata could not be read.")
        except ValueError as exc:
            detail = str(exc)
            if detail.startswith("Invalid conversation_id"):
                return _error_payload("invalid_conversation", detail)
            return _error_payload("unknown_conversation", detail)
        if not isinstance(meta, dict):
            return _error_payload("corrupt_session", "The saved conversation metadata is invalid.")
        try:
            turns = store.load_transcript(conversation_id, strict=True)
        except (ValueError, OSError):
            return _error_payload("corrupt_session", "The saved transcript could not be read.")

        clamped_keep = max(0, min(int(keep_recent), 50))
        clamped_max_chars = max(200, min(int(max_chars), 32000))
        compacted = compact_turns(turns, keep_recent=clamped_keep, max_chars=clamped_max_chars)
        return {"status": "ok", "conversation_id": conversation_id, **compacted}

    @server.tool()
    async def magnitude_search_sessions(
        query: str,
        exclude_conversation_id: str | None = None,
        limit: int = 5,
    ) -> dict[str, Any]:
        """Search saved Magnitude subagent session transcripts and return ranked bounded excerpts."""
        excluded = (
            exclude_conversation_id.strip()
            if isinstance(exclude_conversation_id, str) and exclude_conversation_id.strip()
            else None
        )
        try:
            return store.search_sessions(
                query,
                exclude_conversation_id=excluded,
                limit=limit,
            )
        except ValueError as exc:
            return _error_payload("query_too_vague", str(exc))

    @server.tool(title="Magnitude Chat", meta=PANE_UI_META)
    async def magnitude_open_chat(conversation_id: str | None = None) -> dict[str, Any]:
        """Open the Magnitude Subagent Chat panel (side pane or sidebar)."""
        sessions = store.list_sessions()
        selected_id = conversation_id or (sessions[0]["conversation_id"] if sessions else None)
        transcript = store.load_transcript(selected_id) if selected_id else []
        meta_info: dict[str, Any] | None = None
        if selected_id:
            try:
                meta_info = store.load_metadata(selected_id)
            except ValueError:
                meta_info = None
        try:
            mag_status = await client.get_status()
        except MagnitudeError as exc:
            mag_status = _error_payload(exc.code, exc.detail)

        return {
            "status": "ok",
            "view": "magnitude_chat",
            "magnitude": mag_status,
            "busy": tm.has_active_tasks(),
            "sessions": sessions,
            "selected_conversation_id": selected_id,
            "selected_meta": meta_info,
            "transcript": transcript,
        }

    @server.tool(meta=APP_ONLY_META)
    async def magnitude_ui_integrations() -> dict[str, Any]:
        """Read-only integration inventory; does not launch a backend or mutate configuration."""
        return {"status": "ok", "integrations": integration_inventory(), "live_health_checked": False}

    @server.tool(meta=APP_ONLY_META)
    async def magnitude_ui_list_sessions() -> dict[str, Any]:
        """App-only tool: return Magnitude status, active task state, and saved sessions."""
        try:
            mag_status = await client.get_status()
        except MagnitudeError as exc:
            mag_status = _error_payload(exc.code, exc.detail)
        return {
            "status": "ok",
            "magnitude": mag_status,
            "busy": tm.has_active_tasks(),
            "sessions": store.list_sessions(),
            **_personas_payload(),
        }

    @server.tool()
    async def magnitude_import_conversation(content: str) -> dict[str, Any]:
        """Import Magnitude or Locally Uncensored JSON conversations as read-only transcripts."""
        try:
            transcripts = parse_transcripts(content)
        except ValueError as exc:
            return _error_payload("invalid_transcript", str(exc))
        imported: list[str] = []
        existing_ids: list[str] = []
        imported_turns = 0
        skipped_duplicates = 0
        try:
            for title, turns in transcripts:
                fingerprint = transcript_fingerprint(turns)
                existing_id = store.find_session_by_fingerprint(fingerprint)
                if existing_id is not None:
                    skipped_duplicates += 1
                    existing_ids.append(existing_id)
                    continue
                imported.append(store.import_transcript(turns, title))
                imported_turns += len(turns)
        except OSError:
            for conversation_id in imported:
                store.delete_session(conversation_id)
            return _error_payload("session_store_unavailable", "The transcript could not be saved.")
        primary_id = imported[0] if imported else (existing_ids[0] if existing_ids else None)
        return {
            "status": "ok",
            "conversation_id": primary_id,
            "conversation_ids": imported,
            "skipped_duplicates": skipped_duplicates,
            "turn_count": imported_turns,
        }

    def _read_export(conversation_id: str) -> tuple[str | None, list[dict[str, Any]]]:
        if tm.conversation_busy(conversation_id) is not None:
            raise MagnitudeError("conversation_busy", "Wait for the current turn to finish before exporting.")
        try:
            meta = store.load_metadata(conversation_id)
        except (json.JSONDecodeError, OSError) as exc:
            raise MagnitudeError("corrupt_session", "The saved conversation metadata could not be read.") from exc
        except ValueError as exc:
            raise MagnitudeError("unknown_conversation", "No saved conversation has that identifier.") from exc
        try:
            turns = store.load_transcript(conversation_id, strict=True)
        except (ValueError, OSError) as exc:
            raise MagnitudeError("corrupt_session", "The saved transcript could not be read.") from exc
        title = meta.get("title") if isinstance(meta, dict) else None
        return title if isinstance(title, str) else None, turns

    @server.tool()
    async def magnitude_export_conversation(
        conversation_id: str, format: Literal["json", "markdown"] = "json",
    ) -> dict[str, Any]:
        """Export the saved user and assistant messages as portable transcript text."""
        try:
            _, turns = _read_export(conversation_id)
        except MagnitudeError as exc:
            return _error_payload(exc.code, exc.detail)
        return {"status": "ok", **export_transcript(conversation_id, turns, format)}

    @server.tool()
    async def magnitude_export_conversations(conversation_ids: list[str]) -> dict[str, Any]:
        """Export 1–100 explicitly selected saved conversations as an importable JSON bundle."""
        if not 1 <= len(conversation_ids) <= 100 or len(set(conversation_ids)) != len(conversation_ids):
            return _error_payload("invalid_export", "Provide 1–100 distinct conversation IDs.")
        exports = []
        for conversation_id in conversation_ids:
            try:
                title, turns = _read_export(conversation_id)
            except MagnitudeError as exc:
                return _error_payload(exc.code, exc.detail, conversation_id=conversation_id)
            exports.append((conversation_id, title, turns))
        try:
            return {"status": "ok", **export_bundle(exports)}
        except ValueError as exc:
            return _error_payload("invalid_export", str(exc))

    @server.tool()
    async def magnitude_fork_conversation(
        conversation_id: str,
        up_to_turn: int,
    ) -> dict[str, Any]:
        """Fork a saved conversation up to a 1-indexed turn boundary without altering the original."""
        conflict = tm.conversation_busy(conversation_id)
        if conflict is not None:
            return {"status": "busy", **conflict}
        try:
            fork_id = store.fork_session(conversation_id, up_to_turn)
        except (json.JSONDecodeError, OSError):
            return _error_payload("corrupt_session", "The saved conversation could not be read or forked.")
        except ValueError as exc:
            detail = str(exc)
            if detail.startswith("Invalid conversation_id"):
                return _error_payload("invalid_conversation", detail)
            if detail.startswith("Unknown conversation_id"):
                return _error_payload("unknown_conversation", detail)
            if detail.startswith("up_to_turn"):
                return _error_payload("invalid_turn_index", detail)
            return _error_payload("corrupt_session", detail)
        return {
            "status": "ok",
            "conversation_id": fork_id,
            "forked_from": conversation_id,
            "forked_at_turn": up_to_turn,
            "turn_count": up_to_turn,
            "archive": True,
        }

    @server.tool(meta=APP_ONLY_META)
    async def magnitude_ui_get_session(conversation_id: str) -> dict[str, Any]:
        """App-only tool: return metadata and full turn transcript for a session."""
        try:
            meta_info = store.load_metadata(conversation_id)
        except ValueError as exc:
            return _error_payload("unknown_conversation", str(exc))
        return {
            "status": "ok",
            "conversation_id": conversation_id,
            "meta": meta_info,
            "transcript": store.load_transcript(conversation_id),
        }

    @server.tool()
    async def magnitude_get_child_result(conversation_id: str, trajectory_id: str) -> dict[str, Any]:
        """Read a captured child result within its owning root conversation."""
        try:
            turns = store.load_transcript(conversation_id)
        except ValueError:
            return _error_payload("invalid_conversation", "Invalid root conversation identifier.")
        for turn in reversed(turns):
            for child in turn.get("child_results", []):
                if child["trajectory_id"] == trajectory_id:
                    return {"status": "ok", "conversation_id": conversation_id, "child": child}
        return _error_payload("unknown_child_trajectory", "No child result for this root conversation.")

    @server.tool(meta=APP_ONLY_META)
    async def magnitude_ui_delete_session(conversation_id: str) -> dict[str, Any]:
        """App-only tool: delete a saved session's metadata and transcript."""
        conflict = tm.conversation_busy(conversation_id)
        if conflict is not None:
            return {"status": "busy", **conflict}
        try:
            deleted = store.delete_session(conversation_id)
        except ValueError as exc:
            return _error_payload("invalid_conversation", str(exc))
        if not deleted:
            return _error_payload("unknown_conversation", f"Unknown conversation_id '{conversation_id}'.")
        return {"status": "deleted", "conversation_id": conversation_id}

    @server.tool()
    async def magnitude_status() -> dict[str, Any]:
        """Check Magnitude reachability, active loaded models, and installed catalog."""
        try:
            profile = get_active_harness_profile()
        except ValueError as exc:
            return _error_payload("invalid_harness", str(exc))
        try:
            status = dict(await client.get_status())
            busy = tm.is_busy()
            if busy is not None:
                status["busy"] = busy
            status["harness"] = profile.name
            status["skill_roots"] = [str(p) for p in profile.skill_roots]
            return status
        except MagnitudeError as exc:
            return _error_payload(exc.code, exc.detail)

    @server.tool()
    async def magnitude_load_model(model_id: str) -> dict[str, Any]:
        """Load a specific Magnitude model by ID. Blocked if any subagent task is running."""
        token, conflict = await tm.try_reserve(label=f"loading:{model_id}", exclusive=True)
        if conflict is not None:
            return {"status": "busy", **conflict}
        try:
            return await client.load_model(model_id)
        except MagnitudeError as exc:
            return _error_payload(exc.code, exc.detail)
        finally:
            await tm.release_reservation(token)

    def _memory_context(query: str, workspace: str | None, endpoint: str) -> str | None:
        if not workspace or not query.strip():
            raise ValueError("Project memory requires a workspace and a nonblank search query.")
        if urlparse(endpoint).hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("Project memory context requires a loopback model endpoint.")
        records = memory.search(workspace, query, limit=3, ranked=True)
        if not records:
            return None
        return json.dumps([
            {
                "id": row["id"], "title": row["title"], "source": row["source"],
                "content": row["content"][:1200], "truncated": len(row["content"]) > 1200,
            }
            for row in records
        ], ensure_ascii=False)

    @server.tool()
    async def magnitude_save_project_memory(
        workspace: str,
        title: str,
        content: str,
        source: str,
        memory_id: str | None = None,
        source_conversation_id: str | None = None,
    ) -> dict[str, Any]:
        """Save or replace an explicit local memory in the supplied absolute workspace."""
        try:
            saved_id = memory.save(
                workspace,
                title,
                content,
                source,
                memory_id,
                source_conversation_id=source_conversation_id,
            )
        except ValueError as exc:
            return _error_payload("invalid_memory", str(exc))
        except KeyError:
            return _error_payload("unknown_memory", "No memory with that ID belongs to this workspace.")
        except sqlite3.Error:
            return _error_payload("memory_unavailable", "The project memory database is unavailable.")
        return {"status": "ok", "memory_id": saved_id}

    @server.tool()
    async def magnitude_search_project_memory(
        workspace: str, query: str = "", limit: int = 5, search_mode: Literal["literal", "ranked"] = "literal",
    ) -> dict[str, Any]:
        """Find workspace memories by literal text or ranked term matches. Empty queries list recent entries."""
        try:
            records = memory.search(workspace, query, limit, ranked=search_mode == "ranked")
        except ValueError as exc:
            return _error_payload("invalid_memory", str(exc))
        except sqlite3.Error:
            return _error_payload("memory_unavailable", "The project memory database is unavailable.")
        return {"status": "ok", "memories": records}

    @server.tool()
    async def magnitude_delete_project_memory(workspace: str, memory_id: str) -> dict[str, Any]:
        """Delete a memory belonging to the supplied workspace."""
        try:
            deleted = memory.delete(workspace, memory_id)
        except ValueError as exc:
            return _error_payload("invalid_memory", str(exc))
        except sqlite3.Error:
            return _error_payload("memory_unavailable", "The project memory database is unavailable.")
        if not deleted:
            return _error_payload("unknown_memory", "No memory with that ID belongs to this workspace.")
        return {"status": "ok", "memory_id": memory_id}

    def _personas_payload() -> dict[str, Any]:
        try:
            return {"personas": _persona_catalog() + persona_store.list()}
        except sqlite3.Error:
            return {
                "personas": _persona_catalog(),
                "persona_error": "The custom persona database is unavailable.",
            }

    @server.tool()
    async def magnitude_save_persona(
        name: str,
        instructions: str,
        model: str | None = None,
        persona_id: str | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
    ) -> dict[str, Any]:
        """Create a custom persona or replace an existing custom persona by ID."""
        try:
            persona = persona_store.save(
                name,
                instructions,
                model,
                persona_id,
                temperature=temperature,
                top_p=top_p,
            )
        except ValueError as exc:
            return _error_payload("invalid_persona", str(exc))
        except KeyError:
            return _error_payload("unknown_persona", "Select an existing custom persona.")
        except sqlite3.Error:
            return _error_payload("persona_store_unavailable", "The custom persona database is unavailable.")
        return {"status": "ok", "persona": persona}

    @server.tool()
    async def magnitude_delete_persona(persona_id: str) -> dict[str, Any]:
        """Delete a custom persona. Existing conversations retain their instructions."""
        try:
            deleted = persona_store.delete(persona_id)
        except sqlite3.Error:
            return _error_payload("persona_store_unavailable", "The custom persona database is unavailable.")
        if not deleted:
            return _error_payload("unknown_persona", "Select an existing custom persona.")
        return {"status": "ok", "persona_id": persona_id}

    @server.tool()
    async def magnitude_list_personas() -> dict[str, Any]:
        """List built-in and custom instruction profiles for new subagent sessions."""
        return {"status": "ok", **_personas_payload()}

    @server.tool()
    async def magnitude_save_workflow_preset(
        name: str,
        engine: str,
        mode: str,
        prompt_template: str,
        persona_id: str | None = None,
        max_model_calls: int = 20,
        preset_id: str | None = None,
    ) -> dict[str, Any]:
        """Create or update a declarative workflow preset over an existing subagent runtime."""
        try:
            preset = workflow_presets.save(
                name=name,
                engine=engine,
                mode=mode,
                prompt_template=prompt_template,
                persona_id=persona_id,
                max_model_calls=max_model_calls,
                preset_id=preset_id,
            )
        except ValueError as exc:
            return _error_payload("invalid_workflow_preset", str(exc))
        except KeyError:
            return _error_payload("unknown_workflow_preset", "Select an existing workflow preset.")
        except sqlite3.Error:
            return _error_payload("workflow_preset_store_unavailable", "The workflow preset database is unavailable.")
        return {"status": "ok", "preset": preset}

    @server.tool()
    async def magnitude_list_workflow_presets() -> dict[str, Any]:
        """List saved declarative workflow presets."""
        try:
            presets = workflow_presets.list()
        except sqlite3.Error:
            return _error_payload("workflow_preset_store_unavailable", "The workflow preset database is unavailable.")
        return {"status": "ok", "presets": presets}

    @server.tool()
    async def magnitude_delete_workflow_preset(preset_id: str) -> dict[str, Any]:
        """Delete a saved declarative workflow preset by ID."""
        try:
            deleted = workflow_presets.delete(preset_id)
        except sqlite3.Error:
            return _error_payload("workflow_preset_store_unavailable", "The workflow preset database is unavailable.")
        if not deleted:
            return _error_payload("unknown_workflow_preset", "Select an existing workflow preset.")
        return {"status": "ok", "preset_id": preset_id}

    @server.tool()
    async def magnitude_run_workflow_preset(
        preset_id: str,
        prompt: str,
        workspace: str | None = None,
        model: str | None = None,
        auto_load: bool = False,
    ) -> dict[str, Any]:
        """Run a saved declarative workflow preset using its configured engine."""
        try:
            preset = workflow_presets.get(preset_id)
        except sqlite3.Error:
            return _error_payload("workflow_preset_store_unavailable", "The workflow preset database is unavailable.")
        if preset is None:
            return _error_payload("unknown_workflow_preset", "Select an existing workflow preset.")
        template = preset["prompt_template"]
        rendered = template.replace("{prompt}", prompt) if "{prompt}" in template else f"{template}\n\n{prompt}"
        engine = preset["engine"]
        if engine == "agent":
            return await magnitude_invoke_subagent(
                prompt=rendered,
                workspace=workspace,
                model=model,
                auto_load=auto_load,
                mode=preset["mode"],
                persona_id=preset["persona_id"],
                max_model_calls=preset["max_model_calls"],
            )
        if engine == "deepagents":
            return await magnitude_deepagents_plan(
                prompt=rendered,
                model=model,
                auto_load=auto_load,
            )
        if engine == "mcp_agent":
            return await magnitude_mcp_agent_review(
                prompt=rendered,
                model=model,
                auto_load=auto_load,
            )
        return _error_payload("invalid_workflow_preset", f"Unsupported workflow preset engine '{engine}'.")

    @server.tool()
    async def magnitude_save_workflow_chain(
        name: str,
        steps: list[dict[str, Any]],
        description: str = "",
        mode: str = "readonly",
        variables: dict[str, str] | None = None,
        chain_id: str | None = None,
    ) -> dict[str, Any]:
        """Create or update a bounded multi-step workflow chain."""
        try:
            chain = workflow_chains.save(
                name=name,
                steps=steps,
                description=description,
                mode=mode,
                variables=variables,
                chain_id=chain_id,
            )
        except ValueError as exc:
            return _error_payload("invalid_workflow_chain", str(exc))
        except KeyError:
            return _error_payload("unknown_workflow_chain", "Select an existing workflow chain.")
        except sqlite3.Error:
            return _error_payload("workflow_chain_store_unavailable", "The workflow chain database is unavailable.")
        return {"status": "ok", "chain": chain}

    @server.tool()
    async def magnitude_list_workflow_chains() -> dict[str, Any]:
        """List saved multi-step workflow chains."""
        try:
            chains = workflow_chains.list()
        except sqlite3.Error:
            return _error_payload("workflow_chain_store_unavailable", "The workflow chain database is unavailable.")
        return {"status": "ok", "chains": chains}

    @server.tool()
    async def magnitude_delete_workflow_chain(chain_id: str) -> dict[str, Any]:
        """Delete a saved multi-step workflow chain by ID."""
        try:
            deleted = workflow_chains.delete(chain_id)
        except sqlite3.Error:
            return _error_payload("workflow_chain_store_unavailable", "The workflow chain database is unavailable.")
        if not deleted:
            return _error_payload("unknown_workflow_chain", "Select an existing workflow chain.")
        return {"status": "ok", "chain_id": chain_id}

    @server.tool()
    async def magnitude_run_workflow_chain(
        chain_id: str,
        variables: dict[str, str] | None = None,
        workspace: str | None = None,
        approved_tools: list[str] | None = None,
    ) -> dict[str, Any]:
        """Execute a saved bounded multi-step workflow chain with policy-gated tools and safe variable interpolation."""
        try:
            chain = workflow_chains.get(chain_id)
        except sqlite3.Error:
            return _error_payload("workflow_chain_store_unavailable", "The workflow chain database is unavailable.")
        if chain is None:
            return _error_payload("unknown_workflow_chain", "Select an existing workflow chain.")

        resolved_model: str | None = None

        async def _prompt_runner(prompt: str, instruction: str) -> str:
            nonlocal resolved_model
            if resolved_model is None:
                resolved_model = await client.resolve_model(None, auto_load=False)
            return await client.complete_text(
                resolved_model,
                prompt,
                instruction or "You are a concise, accurate local assistant.",
            )

        async def _tool_runner(tool_name: str, args: dict[str, Any]) -> str:
            if tool_name == "repo_map":
                target_ws = args.get("workspace") or workspace
                if not isinstance(target_ws, str) or not target_ws.strip():
                    raise ValueError("repo_map requires a workspace path.")
                res = build_repo_map(
                    target_ws,
                    query=args.get("query"),
                    limit=max(1, min(int(args.get("limit", 20)), 100)),
                )
                return json.dumps({**res, "rendered": render_repo_map_section(res)})
            if tool_name == "parse_test_output":
                raw_exit = args.get("exit_code")
                exit_code: int | None
                if raw_exit is None or raw_exit == "":
                    exit_code = None
                elif isinstance(raw_exit, bool):
                    raise ValueError("parse_test_output exit_code must be an integer.")
                elif isinstance(raw_exit, int):
                    exit_code = raw_exit
                elif isinstance(raw_exit, str):
                    stripped = raw_exit.strip()
                    exit_code = int(stripped) if stripped else None
                else:
                    raise ValueError("parse_test_output exit_code must be an integer.")
                res = parse_test_output(
                    str(args.get("output", "")),
                    runner=str(args.get("runner", "auto")),
                    exit_code=exit_code,
                )
                return json.dumps(res)
            if tool_name == "search_sessions":
                res = store.search_sessions(
                    str(args.get("query", "")),
                    exclude_conversation_id=args.get("exclude_conversation_id"),
                    limit=int(args.get("limit", 5)),
                )
                return json.dumps(res)
            if tool_name == "search_project_memory":
                target_ws = args.get("workspace") or workspace
                if not isinstance(target_ws, str) or not target_ws.strip():
                    raise ValueError("search_project_memory requires a workspace path.")
                res = memory.search(
                    target_ws,
                    str(args.get("query", "")),
                    int(args.get("limit", 10)),
                    ranked=bool(args.get("ranked", False)),
                )
                return json.dumps(res)
            if tool_name == "ast_preview":
                res = search_python(
                    str(args.get("source", "")),
                    str(args.get("pattern", "")),
                    args.get("replacement"),
                )
                return json.dumps(res)
            if tool_name == "rtk_filter":
                res = filter_output(
                    str(args.get("output", "")),
                    str(args.get("filter_name", "")),
                )
                return json.dumps(res)
            if tool_name == "codemode_search":
                res = await _get_codemode_client().call_mcp_tool(
                    "search_capabilities",
                    {
                        "query": str(args.get("query", "")),
                        "limit": max(1, min(int(args.get("limit", 8)), 25)),
                        "include_cold": bool(args.get("include_cold", True)),
                    },
                )
                return json.dumps(res)
            raise ValueError(f"Unsupported workflow chain tool '{tool_name}'.")

        approved_set = frozenset(
            t.strip() for t in (approved_tools or []) if isinstance(t, str) and t.strip()
        )
        try:
            result = await execute_workflow_chain(
                chain,
                runtime_variables=variables,
                workspace=workspace,
                prompt_runner=_prompt_runner,
                tool_runner=_tool_runner,
                project_memory=memory,
                policy_audit=policy_audit,
                approved_tools=approved_set,
            )
        except (MagnitudeError, CodemodeError) as exc:
            return _error_payload(exc.code, exc.detail)
        except (AstPreviewError, RtkFilterError) as exc:
            return _error_payload(exc.code, str(exc))
        except sqlite3.Error as exc:
            return _error_payload("workflow_chains_unavailable", str(exc))
        except ValueError as exc:
            return _error_payload("invalid_workflow_chain", str(exc))
        return {"chain_id": chain_id, **result}

    @server.tool()
    async def magnitude_list_policy_audit(
        conversation_id: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        """List recent durable tool-policy decisions recorded for this session store."""
        try:
            events = policy_audit.list_events(conversation_id=conversation_id, limit=limit)
        except sqlite3.Error:
            return _error_payload("policy_audit_unavailable", "The policy audit database is unavailable.")
        return {
            "status": "ok",
            "events": events,
        }

    @server.tool()
    async def magnitude_list_pending_approvals(
        conversation_id: str | None = None,
    ) -> dict[str, Any]:
        """List non-expired pending approval requests, optionally filtered by conversation."""
        try:
            approvals = approval_queue.list_pending(conversation_id=conversation_id)
        except sqlite3.Error:
            return _error_payload("approval_queue_unavailable", "The approval queue database is unavailable.")
        return {"status": "ok", "approvals": approvals}

    @server.tool()
    async def magnitude_decide_approval(
        request_id: str,
        decision: Literal["approve", "deny"],
        reason: str = "",
    ) -> dict[str, Any]:
        """Approve or deny a pending approval request (fail-closed on expired or already-decided)."""
        try:
            approval = approval_queue.decide(request_id, decision, reason=reason)
        except KeyError:
            return _error_payload("unknown_approval_request", "No approval request with that ID exists.")
        except ValueError as exc:
            detail = str(exc)
            if detail in ("approval_expired", "approval_already_decided"):
                return _error_payload(detail, f"Approval request '{request_id}' cannot be decided ({detail}).")
            return _error_payload("invalid_approval_decision", detail)
        except sqlite3.Error:
            return _error_payload("approval_queue_unavailable", "The approval queue database is unavailable.")
        return {"status": "ok", "approval": approval}

    @server.tool()
    async def magnitude_stage_change(
        workspace: str,
        rel_path: str,
        new_content: str,
    ) -> dict[str, Any]:
        """Stage a workspace file edit with unified diff preview without modifying disk."""
        try:
            change = staged_changes.stage(workspace, rel_path, new_content)
        except ValueError as exc:
            return _error_payload("invalid_staged_change", str(exc))
        except sqlite3.Error:
            return _error_payload("staged_changes_unavailable", "The staged changes database is unavailable.")
        return {"status": "ok", "change": change}

    @server.tool()
    async def magnitude_apply_staged_change(
        change_id: str,
        conversation_id: str | None = None,
    ) -> dict[str, Any]:
        """Apply a staged change to disk if its base SHA-256 hash still matches."""
        ts = datetime.now(timezone.utc).isoformat()
        try:
            change = staged_changes.apply(change_id)
        except KeyError:
            return _error_payload("unknown_staged_change", "No staged change with that ID exists.")
        except ValueError as exc:
            detail = str(exc)
            if detail.startswith("stale_file:"):
                policy_audit.record_safe(
                    PolicyDecision(
                        "deny",
                        "deny_stale_file",
                        detail,
                        "mcp",
                        "magnitude_apply_staged_change",
                        "coding",
                        ts,
                    ),
                    conversation_id=conversation_id,
                )
                return _error_payload("stale_file", detail)
            return _error_payload("invalid_staged_change", detail)
        except (OSError, sqlite3.Error) as exc:
            return _error_payload("staged_changes_unavailable", f"Failed to apply staged change: {exc}")
        policy_audit.record_safe(
            PolicyDecision(
                "allow",
                "allow_staged_apply",
                f"Applied staged change {change_id} ({change['rel_path']}).",
                "mcp",
                "magnitude_apply_staged_change",
                "coding",
                ts,
            ),
            conversation_id=conversation_id,
        )
        return {"status": "ok", "change": change}

    @server.tool()
    async def magnitude_discard_staged_change(
        change_id: str,
        conversation_id: str | None = None,
    ) -> dict[str, Any]:
        """Discard a pending staged change without modifying disk."""
        ts = datetime.now(timezone.utc).isoformat()
        try:
            discarded = staged_changes.discard(change_id)
        except sqlite3.Error:
            return _error_payload("staged_changes_unavailable", "The staged changes database is unavailable.")
        if not discarded:
            return _error_payload("unknown_staged_change", "No pending staged change with that ID exists.")
        policy_audit.record_safe(
            PolicyDecision(
                "allow",
                "allow_staged_discard",
                f"Discarded staged change {change_id}.",
                "mcp",
                "magnitude_discard_staged_change",
                "coding",
                ts,
            ),
            conversation_id=conversation_id,
        )
        return {"status": "ok", "change_id": change_id, "discarded": True}

    @server.tool()
    async def magnitude_list_staged_changes(
        workspace: str | None = None,
        status: str = "staged",
    ) -> dict[str, Any]:
        """List staged workspace changes, optionally filtered by workspace and status."""
        try:
            changes = staged_changes.list(
                workspace=workspace,
                status=None if status == "all" else status,
            )
        except ValueError as exc:
            return _error_payload("invalid_staged_change", str(exc))
        except sqlite3.Error:
            return _error_payload("staged_changes_unavailable", "The staged changes database is unavailable.")
        return {"status": "ok", "changes": changes}

    @server.tool()
    async def magnitude_create_checkpoint(
        workspace: str,
        rel_paths: list[str],
        conversation_id: str | None = None,
        label: str = "",
    ) -> dict[str, Any]:
        """Snapshot 1..100 workspace files into a bounded turn checkpoint before editing."""
        try:
            checkpoint = checkpoints.create_checkpoint(
                workspace,
                rel_paths,
                conversation_id=conversation_id,
                label=label,
            )
        except ValueError as exc:
            return _error_payload("invalid_checkpoint", str(exc))
        except (OSError, sqlite3.Error) as exc:
            return _error_payload("checkpoints_unavailable", f"Failed to create checkpoint: {exc}")
        return {"status": "ok", "checkpoint": checkpoint}

    @server.tool()
    async def magnitude_list_checkpoints(
        workspace: str,
        conversation_id: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """List recent workspace turn checkpoints with per-state entry counts."""
        try:
            items = checkpoints.list_checkpoints(
                workspace,
                conversation_id=conversation_id,
                limit=limit,
            )
        except ValueError as exc:
            return _error_payload("invalid_checkpoint", str(exc))
        except sqlite3.Error:
            return _error_payload("checkpoints_unavailable", "The checkpoints database is unavailable.")
        return {"status": "ok", "checkpoints": items}

    @server.tool()
    async def magnitude_rewind_checkpoint(
        checkpoint_id: str,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Rewind workspace files to their pre-turn state at or after `checkpoint_id`."""
        try:
            result = checkpoints.rewind(checkpoint_id, dry_run=dry_run)
        except KeyError:
            return _error_payload("unknown_checkpoint", f"No checkpoint with ID '{checkpoint_id}' exists.")
        except ValueError as exc:
            return _error_payload("invalid_checkpoint_rewind", str(exc))
        except (OSError, sqlite3.Error) as exc:
            return _error_payload("checkpoints_unavailable", f"Failed to rewind checkpoint: {exc}")
        return {"status": "ok", "rewind": result}

    @server.tool()
    async def magnitude_orchestrate_turn(
        task: str,
        mode: Literal["coding", "readonly", "chat"] = "coding",
        workspace: str | None = None,
        max_skills: int = 3,
        max_tools: int = 5,
    ) -> dict[str, Any]:
        """Run Codemode capability orchestration and return a compact brief plus raw plan."""
        payload: dict[str, Any] = {
            "task": task,
            "surface": "code" if mode == "coding" else "agent",
            "workspaceHints": {"hasSourceRepo": True} if workspace else None,
            "maxSkills": max(1, min(int(max_skills), 10)),
            "maxTools": max(1, min(int(max_tools), 20)),
        }
        try:
            res = await _get_codemode_client().orchestrate(payload)
        except CodemodeError as exc:
            return _error_payload(exc.code, exc.detail)
        return {"status": "ok", "brief": format_capability_brief(res), "result": res}

    @server.tool()
    async def magnitude_search_capabilities(
        query: str,
        limit: int = 8,
        include_cold: bool = True,
    ) -> dict[str, Any]:
        """Search Codemode MCP capabilities across active and cold catalogs."""
        try:
            res = await _get_codemode_client().call_mcp_tool(
                "search_capabilities",
                {
                    "query": query,
                    "limit": max(1, min(int(limit), 25)),
                    "include_cold": include_cold,
                },
            )
        except CodemodeError as exc:
            return _error_payload(exc.code, exc.detail)
        return {"status": "ok", "result": res}

    @server.tool()
    async def magnitude_search_providers() -> dict[str, Any]:
        """List supported web search providers and key presence status without exposing secrets."""
        return {"status": "ok", "providers": search_provider_catalog()}

    @server.tool()
    async def magnitude_get_capability_details(
        capability_ids: list[str],
        include_raw_schema: bool = False,
    ) -> dict[str, Any]:
        """Inspect Codemode capability schemas and prerequisites before executing."""
        try:
            res = await _get_codemode_client().call_mcp_tool(
                "get_capability_details",
                {
                    "capability_ids": capability_ids[:20],
                    "include_raw_schema": include_raw_schema,
                },
            )
        except CodemodeError as exc:
            return _error_payload(exc.code, exc.detail)
        return {"status": "ok", "result": res}

    @server.tool()
    async def magnitude_execute_capability(
        capability_id: str,
        arguments: dict[str, Any] | None = None,
        mode: Literal["coding", "readonly", "chat"] = "coding",
        approval_token: str | None = None,
        conversation_id: str | None = None,
    ) -> dict[str, Any]:
        """Execute a Codemode MCP capability subject to mode policy and explicit approval."""
        decision = evaluate_tool_policy(
            "magnitude_execute_capability",
            arguments,
            mode=mode,
            route="codemode_gateway",
        )
        level = resolve_permission_level("magnitude_execute_capability", decision)
        if level == "deny":
            policy_audit.record_safe(decision, conversation_id=conversation_id)
            return _error_payload("capability_denied", decision.reason)
        token_value = (approval_token or "").strip()
        if level == "ask" and not token_value:
            policy_audit.record_safe(
                PolicyDecision(
                    "deny",
                    "deny_approval_required",
                    "Explicit approval_token required in coding mode.",
                    decision.route,
                    decision.tool_name,
                    decision.mode,
                    decision.timestamp,
                ),
                conversation_id=conversation_id,
            )
            return {
                "status": "pending_approval",
                "error": "approval_required",
                "capability_id": capability_id,
                "detail": "An explicit operator approval_token is required to execute capabilities in coding mode.",
            }
        if level == "ask" and token_value:
            policy_audit.record_safe(
                PolicyDecision(
                    "allow",
                    "allow_with_approval_token",
                    decision.reason,
                    decision.route,
                    decision.tool_name,
                    decision.mode,
                    decision.timestamp,
                ),
                conversation_id=conversation_id,
            )
        else:
            policy_audit.record_safe(decision, conversation_id=conversation_id)
        exec_args: dict[str, Any] = {
            "mode": "single",
            "capability_id": capability_id,
            "arguments": arguments or {},
        }
        if token_value:
            exec_args["approval_token"] = token_value
        try:
            res = await _get_codemode_client().call_mcp_tool("execute", exec_args)
        except CodemodeError as exc:
            return _error_payload(exc.code, exc.detail)
        return {"status": "ok", "result": res}

    @server.tool(meta=INLINE_UI_META)
    async def magnitude_invoke_subagent(
        prompt: str,
        workspace: str | None = None,
        model: str | None = None,
        auto_load: bool = False,
        mode: Literal["coding", "readonly", "chat"] = "coding",
        profile: Literal["lightweight", "full"] = "lightweight",
        skills: list[str] | None = None,
        mcp_servers: list[str] | None = None,
        system_instructions: str | None = None,
        allow_shell: bool = False,
        allow_web: bool = False,
        max_tool_calls: int = 30,
        max_model_calls: int = 20,
        enable_subagents: bool = False,
        enable_ast_grep: bool = False,
        enable_rtk: bool = False,
        max_subagent_depth: int = 2,
        wait_seconds: int = 30,
        output_mode: OutputMode = "text",
        constrain_summary: bool = False,
        subagent_roles: list[str] | None = None,
        persona_id: str | None = None,
        project_memory_query: str | None = None,
        smart_routing: bool = False,
    ) -> dict[str, Any]:
        """Invoke a local Magnitude SDK subagent; json_summary is for new tool-free chat only."""
        wait_error = _validate_wait_seconds(wait_seconds)
        if wait_error is not None:
            return wait_error
        custom_system_instructions = system_instructions
        persona_temperature: float | None = None
        persona_top_p: float | None = None
        if persona_id is not None:
            builtin = PERSONAS.get(persona_id)
            if builtin is not None:
                instructions = builtin[1]
            else:
                try:
                    custom = persona_store.get(persona_id)
                except sqlite3.Error:
                    return _error_payload("persona_store_unavailable", "The custom persona database is unavailable.")
                if custom is None:
                    return _error_payload("unknown_persona", "Select an ID from magnitude_list_personas.")
                instructions = custom["instructions"]
                persona_temperature = custom.get("temperature")
                persona_top_p = custom.get("top_p")
                if model is None:
                    model = custom["model"]
            if system_instructions:
                instructions = f"{instructions}\n\n{system_instructions}"
            system_instructions = instructions

        json_summary = output_mode == "json_summary"
        if smart_routing and json_summary:
            return _error_payload("invalid_request", "smart_routing is unavailable in json_summary mode.")
        memory_context = None
        if project_memory_query is not None:
            if json_summary:
                return _error_payload("invalid_request", "Project memory is unavailable in json_summary mode.")
            try:
                memory_context = _memory_context(project_memory_query, workspace, client.base_url)
            except ValueError as exc:
                return _error_payload("invalid_memory", str(exc))
            except sqlite3.Error:
                return _error_payload("memory_unavailable", "The project memory database is unavailable.")
        if constrain_summary and not json_summary:
            return _error_payload("invalid_request", "constrain_summary requires json_summary.")
        if json_summary and (
            mode != "chat" or workspace is not None or skills or mcp_servers
            or allow_shell or allow_web or enable_subagents or enable_ast_grep or enable_rtk or subagent_roles is not None
        ):
            return _error_payload(
                "invalid_request", "json_summary requires a new chat without workspace, skills, MCP, shell, web, or subagents"
            )
        if json_summary:
            try:
                client.validate_text_endpoint()
            except MagnitudeError as exc:
                return _error_payload(exc.code, exc.detail)
        token, conflict = await tm.try_reserve(label=model or "active-model", exclusive=auto_load)
        if conflict is not None:
            return {"status": "busy", **conflict}

        try:
            try:
                if json_summary:
                    client.validate_text_endpoint()
                resolved_model = await client.resolve_model(model, auto_load=auto_load)
                if constrain_summary and not client.supports_summary_constraint(resolved_model):
                    return _error_payload(
                        "unsupported_summary_constraint",
                        "Provider schema was verified only on local Magnitude with the pinned Qwen GGUF.",
                    )
            except MagnitudeError as exc:
                return _error_payload(exc.code, exc.detail)

            capability_brief: str | None = None
            if smart_routing and not json_summary:
                brief, _ = await orchestrate_agent_turn(
                    prompt,
                    mode=mode,
                    workspace=workspace,
                    client=codemode_client,
                    enabled=True,
                )
                capability_brief = brief or None

            req = AgentRunRequest(
                prompt=prompt,
                project_memory_context=memory_context,
                capability_brief=capability_brief,
                smart_routing=smart_routing,
                model=resolved_model,
                base_url=client.base_url,
                workspace=workspace,
                mode=mode,
                profile=profile,
                skills=skills,
                mcp_servers=mcp_servers,
                system_instructions=system_instructions,
                custom_system_instructions=custom_system_instructions,
                persona_id=persona_id,
                allow_shell=allow_shell,
                allow_web=allow_web,
                max_tool_calls=max_tool_calls,
                max_model_calls=max_model_calls,
                enable_subagents=enable_subagents,
                enable_ast_grep=enable_ast_grep,
                enable_rtk=enable_rtk,
                max_subagent_depth=max_subagent_depth,
                output_mode=output_mode,
                constrain_summary=constrain_summary,
                subagent_roles=subagent_roles,
                temperature=persona_temperature,
                top_p=persona_top_p,
            )
            agent_config: LocalOpenAIAgentConfig | None = None
            try:
                if not json_summary:
                    agent_config, _ = build_agent_config(req, store.save_dir)
            except ValueError as exc:
                return _error_payload("invalid_request", str(exc))

            return await tm.start_task(
                req,
                _summary_runner if json_summary else _runner_with_config(agent_config),
                wait_seconds=wait_seconds,
                reservation_token=token,
            )
        finally:
            await tm.release_reservation(token)

    @server.tool()
    async def magnitude_microsandbox_probe(wait_seconds: int = 30) -> dict[str, Any]:
        """Run the fixed two-guest isolation probe, not arbitrary commands or model inference."""
        from magnitude_subagent.microsandbox_adapter import configured_runtime, run_microsandbox_probe

        if not 0 <= wait_seconds <= 30:
            return _error_payload("invalid_request", "wait_seconds must be 0..30")
        try:
            root, python = configured_runtime()
        except (RuntimeError, OSError):
            return _error_payload("microsandbox_unavailable", "Pinned runtime and cached image required.")
        token, conflict = await tm.try_reserve(label="microsandbox-probe", exclusive=True)
        if conflict is not None:
            return {"status": "busy", **conflict}
        try:
            req = AgentRunRequest(prompt="Fixed isolation probe", model="fixed-isolation-probe",
                                  base_url=client.base_url, mode="chat")

            async def runner(request: AgentRunRequest, on_progress=None) -> AgentRunResult:
                return await run_microsandbox_probe(root, python, on_progress)

            return await tm.start_task(req, runner, wait_seconds=wait_seconds,
                                       reservation_token=token, exclusive_task=True)
        finally:
            await tm.release_reservation(token)

    async def _run_exclusive_workflow(
        label: str,
        prompt: str,
        model: str | None,
        wait_seconds: int,
        auto_load: bool,
        prepare: Callable[[], Any],
        execute: Callable[[AgentRunRequest, Any, Any], Awaitable[AgentRunResult]],
    ) -> dict[str, Any]:
        try:
            runtime = prepare()
        except MagnitudeError as exc:
            return _error_payload(exc.code, exc.detail)
        wait_error = _validate_wait_seconds(wait_seconds, maximum=30)
        if wait_error is not None:
            return wait_error
        token, conflict = await tm.try_reserve(label=label, exclusive=True)
        if conflict is not None:
            return {"status": "busy", **conflict}
        try:
            try:
                resolved = await client.resolve_model(model, auto_load=auto_load)
            except MagnitudeError as exc:
                return _error_payload(exc.code, exc.detail)
            req = AgentRunRequest(prompt=prompt, model=resolved, base_url=client.base_url, mode="chat")

            async def runner(request: AgentRunRequest, on_progress: Any = None) -> AgentRunResult:
                return await execute(request, runtime, on_progress)

            return await tm.start_task(
                req, runner, wait_seconds=wait_seconds, reservation_token=token, exclusive_task=True
            )
        finally:
            await tm.release_reservation(token)

    @server.tool()
    async def magnitude_mcp_agent_review(
        prompt: str, model: str | None = None, wait_seconds: int = 30, auto_load: bool = False,
    ) -> dict[str, Any]:
        """Run explicit MCP Agent security/API/test review and synthesis using inline text."""
        from magnitude_subagent.mcp_agent_workflows import configured_runtime, run_review, validate_request

        def _prepare() -> Path:
            validate_request(client, prompt)
            return configured_runtime()

        return await _run_exclusive_workflow(
            "mcp-agent-review",
            prompt,
            model,
            wait_seconds,
            auto_load,
            _prepare,
            lambda request, python, on_progress=None: run_review(request, client, python, on_progress),
        )

    @server.tool()
    async def magnitude_deepagents_plan(
        prompt: str, model: str | None = None, wait_seconds: int = 30, auto_load: bool = False,
    ) -> dict[str, Any]:
        """Run an explicit single-turn Deep Agents plan with virtual scratch only."""
        from magnitude_subagent.deepagents_adapter import configured_runtime, run_deepagents_plan, validate_request

        def _prepare() -> Path:
            validate_request(client, prompt)
            return configured_runtime()

        return await _run_exclusive_workflow(
            "deepagents-plan",
            prompt,
            model,
            wait_seconds,
            auto_load,
            _prepare,
            lambda request, python, on_progress=None: run_deepagents_plan(request, client, python, on_progress),
        )

    @server.tool()
    async def magnitude_pal_chat(prompt: str, model: str | None = None, wait_seconds: int = 30) -> dict[str, Any]:
        """Run explicit local PAL chat, single turn, no workspace or tools. Requires configured sidecar."""
        from magnitude_subagent.pal_adapter import configured_runtime, run_pal_chat, validate_request

        def _prepare() -> tuple[Path, Path]:
            validate_request(client, prompt)
            return configured_runtime()

        return await _run_exclusive_workflow(
            "pal-chat",
            prompt,
            model,
            wait_seconds,
            False,
            _prepare,
            lambda request, runtime, on_progress=None: run_pal_chat(request, client, runtime[0], runtime[1], on_progress),
        )

    @server.tool()
    async def magnitude_plan_documentation(
        brief: str, model: str | None = None, use_word_count: bool = False,
    ) -> dict[str, Any]:
        """Return a typed documentation outline using the planner extra and a Ready local model. Never applies edits."""
        from magnitude_subagent.typed_planner import (
            make_documentation_plan, make_documentation_plan_with_word_count,
            require_planner_extra, validate_planner_request,
        )

        try:
            validate_planner_request(client, brief)
            require_planner_extra()
        except MagnitudeError as exc:
            return _error_payload(exc.code, exc.detail)
        token, conflict = await tm.try_reserve(label="documentation-planner", exclusive=True)
        if conflict is not None:
            return {"status": "busy", **conflict}
        try:
            resolved_model = await client.resolve_model(model, auto_load=False)
            if use_word_count:
                plan, count = await make_documentation_plan_with_word_count(client, resolved_model, brief)
                return {"status": "ok", "model": resolved_model, "plan": plan.model_dump(), "brief_word_count": count}
            plan = await make_documentation_plan(client, resolved_model, brief)
            return {"status": "ok", "model": resolved_model, "plan": plan.model_dump()}
        except MagnitudeError as exc:
            return _error_payload(exc.code, exc.detail)
        finally:
            await tm.release_reservation(token)

    @server.tool(meta=INLINE_UI_META)
    async def magnitude_send_message(
        conversation_id: str,
        message: str,
        auto_load: bool = False,
        wait_seconds: int = 30,
        project_memory_query: str | None = None,
        smart_routing: bool = False,
    ) -> dict[str, Any]:
        """Continue an existing Magnitude subagent conversation by conversation_id."""
        wait_error = _validate_wait_seconds(wait_seconds)
        if wait_error is not None:
            return wait_error
        token, conflict = await tm.try_reserve(
            label=f"resume:{conversation_id}", exclusive=auto_load,
            conversation_id=conversation_id,
        )
        if conflict is not None:
            return {"status": "busy", **conflict}

        try:
            try:
                meta = store.load_metadata(conversation_id)
            except ValueError as exc:
                return _error_payload("unknown_conversation", str(exc))
            except OSError as exc:
                return _error_payload("corrupt_session", str(exc))

            if isinstance(meta, dict) and (
                meta.get("imported_transcript") is True
                or meta.get("archive") is True
                or meta.get("mode") == "archive"
            ):
                return _error_payload("archived_conversation", "Archived conversations and imported transcripts are read-only.")

            if not isinstance(meta, dict) or not meta.get("model"):
                return _error_payload(
                    "corrupt_session",
                    f"Session metadata for '{conversation_id}' is missing required 'model' field.",
                )

            endpoint = str(meta.get("base_url") or client.base_url)
            memory_context = None
            if project_memory_query is not None:
                try:
                    memory_context = _memory_context(project_memory_query, meta.get("workspace"), endpoint)
                except ValueError as exc:
                    return _error_payload("invalid_memory", str(exc))
                except sqlite3.Error:
                    return _error_payload("memory_unavailable", "The project memory database is unavailable.")

            expected_model = str(meta["model"])
            try:
                if client.uses_local_cli:
                    active_models = await client.get_active_models()
                else:
                    active_models = [await client.resolve_model(expected_model, auto_load=False)]
            except MagnitudeError as exc:
                return _error_payload(exc.code, exc.detail)

            if expected_model not in active_models:
                if not auto_load:
                    return _error_payload(
                        "model_mismatch",
                        f"Session '{conversation_id}' uses model '{expected_model}', "
                        f"but Magnitude currently has {active_models} loaded. "
                        "Pass auto_load=True or call magnitude_load_model first.",
                        expected_model=expected_model,
                        active_model=active_models[0] if active_models else None,
                        active_models=active_models,
                    )
                try:
                    await client.load_model(expected_model)
                except MagnitudeError as exc:
                    return _error_payload(exc.code, exc.detail)

            mode_val: AgentMode = meta.get("mode", "coding")
            profile_val: AgentProfile = meta.get("profile", "lightweight")
            try:
                max_tool_calls_val = int(meta.get("max_tool_calls", 30))
                max_model_calls_val = int(meta.get("max_model_calls", 20))
                max_depth_val = int(meta.get("max_subagent_depth", 2))
            except (TypeError, ValueError) as exc:
                return _error_payload(
                    "corrupt_session",
                    f"Session metadata for '{conversation_id}' has invalid numeric field: {exc}",
                )

            raw_persona_id = meta.get("persona_id")
            persona_id_val = raw_persona_id if isinstance(raw_persona_id, str) else None
            fallback_instructions = meta.get("system_instructions")
            raw_custom_instructions = meta.get("custom_system_instructions")
            custom_instructions_val = (
                raw_custom_instructions if isinstance(raw_custom_instructions, str) and raw_custom_instructions else None
            )
            try:
                resolved_instructions, source = resolve_persona_instructions(
                    persona_store, persona_id_val, fallback_instructions,
                )
            except sqlite3.Error:
                resolved_instructions = fallback_instructions
                source = "fallback" if fallback_instructions else "none"
            if source == "live" and custom_instructions_val:
                resolved_instructions = (
                    f"{resolved_instructions}\n\n{custom_instructions_val}"
                    if resolved_instructions
                    else custom_instructions_val
                )

            capability_brief: str | None = None
            if smart_routing:
                brief, _ = await orchestrate_agent_turn(
                    message,
                    mode=mode_val,
                    workspace=meta.get("workspace"),
                    client=codemode_client,
                    enabled=True,
                )
                capability_brief = brief or None

            req = AgentRunRequest(
                prompt=message,
                project_memory_context=memory_context,
                capability_brief=capability_brief,
                smart_routing=smart_routing,
                model=expected_model,
                base_url=endpoint,
                workspace=meta.get("workspace"),
                mode=mode_val,
                profile=profile_val,
                skills=meta.get("skills"),
                mcp_servers=meta.get("mcp_servers"),
                system_instructions=resolved_instructions,
                custom_system_instructions=custom_instructions_val,
                persona_id=persona_id_val,
                allow_shell=bool(meta.get("allow_shell", False)),
                allow_web=bool(meta.get("allow_web", False)),
                max_tool_calls=max_tool_calls_val,
                max_model_calls=max_model_calls_val,
                enable_subagents=bool(meta.get("enable_subagents", False)),
                enable_ast_grep=bool(meta.get("enable_ast_grep", False)),
                enable_rtk=bool(meta.get("enable_rtk", False)),
                max_subagent_depth=max_depth_val,
                subagent_roles=meta.get("subagent_roles"),
                conversation_id=conversation_id,
            )
            try:
                agent_config, _ = build_agent_config(req, store.save_dir)
            except ValueError as exc:
                return _error_payload("invalid_request", str(exc))

            return await tm.start_task(
                req, _runner_with_config(agent_config), wait_seconds=wait_seconds, reservation_token=token
            )
        finally:
            await tm.release_reservation(token)

    @server.tool()
    async def magnitude_task_status(task_id: str, wait_seconds: int = 0) -> dict[str, Any]:
        """Check status of a running or finished Magnitude subagent task."""
        wait_error = _validate_wait_seconds(wait_seconds)
        if wait_error is not None:
            return wait_error
        return await tm.get_status(task_id, wait_seconds=wait_seconds)

    @server.tool()
    async def magnitude_cancel_task(task_id: str) -> dict[str, Any]:
        """Cancel an in-flight Magnitude subagent task."""
        return await tm.cancel_task(task_id)

    server._magnitude_task_manager = tm  # type: ignore[attr-defined]
    return server


_CLI_COMMANDS = frozenset({"install", "uninstall", "harnesses", "doctor", "-h", "--help"})


def run(argv: list[str] | None = None) -> None:
    """Entrypoint for the `magnitude-subagent` stdio MCP server and installer CLI."""
    args = sys.argv[1:] if argv is None else argv
    if args and args[0] in _CLI_COMMANDS:
        from magnitude_subagent.cli_installer import cli_main

        raise SystemExit(cli_main(args))

    logging.basicConfig(
        level=logging.WARNING,
        stream=sys.stderr,
        format="[magnitude-subagent] %(levelname)s %(message)s",
    )
    server = create_server()
    server.run(transport="stdio")


if __name__ == "__main__":
    run()
