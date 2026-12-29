"""Check the production MCP stdio contract. Pass --live to exercise the active model."""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SERVER_DIR = Path(__file__).resolve().parent.parent
APP_URI = "ui://magnitude-subagent/chat.html"
APP_MIME = "text/html;profile=mcp-app"
PANE_KEY = "com.google.antigravity/ui"
FIXTURE_NAME = "magnitude-smoke-fixture.txt"
REQUEST_TIMEOUT = 15
LIVE_TURN_TIMEOUT = 90

# Wire expectations are intentionally independent of the server implementation.
TOOL_META = {
    "magnitude_status": {},
    "magnitude_ast_preview": {},
    "magnitude_rtk_filter": {},
    "magnitude_parse_test_output": {},
    "magnitude_repo_map": {},
    "magnitude_inspect_project_rules": {},
    "magnitude_compact_context": {},
    "magnitude_search_sessions": {},
    "magnitude_get_child_result": {},
    "magnitude_validate_json_summary": {},
    "magnitude_plan_documentation": {},
    "magnitude_pal_chat": {},
    "magnitude_deepagents_plan": {},
    "magnitude_microsandbox_probe": {},
    "magnitude_mcp_agent_review": {},
    "magnitude_list_personas": {},
    "magnitude_list_policy_audit": {},
    "magnitude_list_pending_approvals": {},
    "magnitude_decide_approval": {},
    "magnitude_stage_change": {},
    "magnitude_apply_staged_change": {},
    "magnitude_discard_staged_change": {},
    "magnitude_list_staged_changes": {},
    "magnitude_create_checkpoint": {},
    "magnitude_list_checkpoints": {},
    "magnitude_rewind_checkpoint": {},
    "magnitude_export_conversation": {},
    "magnitude_export_conversations": {},
    "magnitude_fork_conversation": {},
    "magnitude_import_conversation": {},
    "magnitude_save_project_memory": {},
    "magnitude_search_project_memory": {},
    "magnitude_delete_project_memory": {},
    "magnitude_save_persona": {},
    "magnitude_delete_persona": {},
    "magnitude_save_workflow_preset": {},
    "magnitude_list_workflow_presets": {},
    "magnitude_delete_workflow_preset": {},
    "magnitude_run_workflow_preset": {},
    "magnitude_save_workflow_chain": {},
    "magnitude_list_workflow_chains": {},
    "magnitude_delete_workflow_chain": {},
    "magnitude_run_workflow_chain": {},
    "magnitude_orchestrate_turn": {},
    "magnitude_search_capabilities": {},
    "magnitude_search_providers": {},
    "magnitude_get_capability_details": {},
    "magnitude_execute_capability": {},
    "magnitude_load_model": {},
    "magnitude_invoke_subagent": {"ui": {"resourceUri": APP_URI}},
    "magnitude_send_message": {"ui": {"resourceUri": APP_URI}},
    "magnitude_task_status": {},
    "magnitude_cancel_task": {},
    "magnitude_open_chat": {
        "ui": {"resourceUri": APP_URI},
        PANE_KEY: {
            "entrypoints": [
                {"type": "aux_pane", "title": "Magnitude Chat"},
                {"type": "global", "title": "Magnitude Chat"},
            ],
        },
    },
    "magnitude_ui_integrations": {"ui": {"visibility": ["app"]}},
    "magnitude_ui_list_sessions": {"ui": {"visibility": ["app"]}},
    "magnitude_ui_get_session": {"ui": {"visibility": ["app"]}},
    "magnitude_ui_delete_session": {"ui": {"visibility": ["app"]}},
}


def production_parameters(home: Path, cwd: Path) -> StdioServerParameters:
    uv = shutil.which("uv")
    if uv:
        command = uv
        args = ["--directory", str(SERVER_DIR), "run", "--no-sync", "magnitude-subagent"]
    else:
        command = sys.executable
        args = ["-m", "magnitude_subagent.main"]
    return StdioServerParameters(
        command=command,
        args=args,
        cwd=cwd,
        env={
            "HOME": str(home),
            "USERPROFILE": str(home),
            "MAGNITUDE_MAX_CONCURRENT_TASKS": "1",
            "MAGNITUDE_PAL_ROOT": "",
            "MAGNITUDE_DEEPAGENTS_ROOT": "",
            "MAGNITUDE_MCP_AGENT_ROOT": "",
        },
    )


def live_parameters(storage: Path, workspace: Path) -> StdioServerParameters:
    # Preserve the CLI's actual home so it can observe the already-active model.
    bootstrap = (
        "import sys; from pathlib import Path; "
        "from magnitude_subagent.agent_runner import SessionStore; "
        "from magnitude_subagent.main import create_server; "
        "create_server(session_store=SessionStore(Path(sys.argv[1]))).run(transport='stdio')"
    )
    return StdioServerParameters(
        command=sys.executable,
        args=["-c", bootstrap, str(storage)],
        cwd=workspace,
        env={"MAGNITUDE_MAX_CONCURRENT_TASKS": "1"},
    )


@asynccontextmanager
async def connect(params: StdioServerParameters):
    transport_errors = []

    async def on_message(message):
        if isinstance(message, Exception):
            transport_errors.append(message)

    async with stdio_client(params) as (read, write):
        async with ClientSession(
            read, write, read_timeout_seconds=REQUEST_TIMEOUT, message_handler=on_message
        ) as session:
            yield session
    assert not transport_errors, f"Invalid stdio messages: {transport_errors!r}"


async def check_contract(session: ClientSession) -> None:
    init = await session.initialize()
    assert init.server_info.name == "magnitude-subagent", init.server_info
    tool_list = (await session.list_tools()).tools
    actual_meta = {tool.name: tool.meta or {} for tool in tool_list}
    assert sorted(tool.name for tool in tool_list) == sorted(TOOL_META), (
        f"Unexpected tool names: {sorted(actual_meta)}"
    )
    assert actual_meta == TOOL_META

    resources = (await session.list_resources()).resources
    pairs = [(str(resource.uri), resource.mime_type) for resource in resources]
    assert pairs == [(APP_URI, APP_MIME)]
    assert resources[0].meta == {"ui": {"prefersBorder": False}}
    resource = await session.read_resource(APP_URI)
    assert len(resource.contents) == 1
    content = resource.contents[0]
    assert str(content.uri) == APP_URI
    assert content.mime_type == APP_MIME
    html = getattr(content, "text", "").lstrip().lower()
    assert html.startswith("<!doctype html")
    assert "<html" in html and "ui not built yet" not in html


async def call_tool(session: ClientSession, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    result = await session.call_tool(name, arguments)
    assert not result.is_error, f"{name} returned an MCP error: {result.content}"
    if result.structured_content is not None:
        return result.structured_content
    assert result.content and result.content[0].type == "text", result
    payload = json.loads(result.content[0].text)
    assert isinstance(payload, dict), payload
    return payload


async def await_completed(
    session: ClientSession, result: dict[str, Any], *, timeout: float
) -> dict[str, Any]:
    task_id = result.get("task_id")
    try:
        async with asyncio.timeout(timeout):
            while result.get("status") == "running":
                assert task_id, result
                result = await call_tool(
                    session, "magnitude_task_status", {"task_id": task_id, "wait_seconds": 2}
                )
                assert result.get("task_id") == task_id, result
    except TimeoutError as exc:
        raise TimeoutError(f"Task {task_id} did not complete within {timeout:g}s") from exc
    assert result.get("status") == "completed", result
    return result


async def exercise_live_model(session: ClientSession, workspace: Path) -> None:
    status = await call_tool(session, "magnitude_status", {})
    assert status.get("status") == "ok", status
    if not status.get("default_model"):
        raise RuntimeError(
            f"No active model confirmed Ready (readiness: {status.get('model_readiness')})"
        )
    model = status["default_model"]
    print(f"[smoke] Active model: {model}", file=sys.stderr)
    first = await call_tool(
        session,
        "magnitude_invoke_subagent",
        {
            "prompt": "List the files in the workspace using list_directory and report the exact filename.",
            "workspace": str(workspace),
            "model": model,
            "auto_load": False,
            "mode": "readonly",
            "profile": "lightweight",
            "skills": [],
            "mcp_servers": [],
            "allow_shell": False,
            "allow_web": False,
            "enable_subagents": False,
            "wait_seconds": 0,
        },
    )
    first = await await_completed(session, first, timeout=LIVE_TURN_TIMEOUT)
    assert first["model"] == model and FIXTURE_NAME in first["text"], first
    conversation_id = first["conversation_id"]
    assert conversation_id, first

    follow_up = await call_tool(
        session,
        "magnitude_send_message",
        {
            "conversation_id": conversation_id,
            "message": "Repeat the exact filename you reported in the previous turn.",
            "auto_load": False,
            "wait_seconds": 0,
        },
    )
    follow_up = await await_completed(session, follow_up, timeout=LIVE_TURN_TIMEOUT)
    assert follow_up["conversation_id"] == conversation_id, follow_up
    assert follow_up["model"] == model and FIXTURE_NAME in follow_up["text"], follow_up


async def main(*, live: bool) -> int:
    with TemporaryDirectory(prefix="magnitude-stdio-smoke-") as directory:
        root = Path(directory)
        home = root / "home"
        home.mkdir()
        workspace = root / "workspace"
        workspace.mkdir()
        if live:
            (workspace / FIXTURE_NAME).write_text("A benign smoke-test fixture.", encoding="utf-8")
        async with connect(production_parameters(home, workspace)) as session:
            await check_contract(session)
            print("[smoke] Production stdio contract passed", file=sys.stderr)
        if live:
            async with connect(live_parameters(root / "sessions", workspace)) as session:
                await session.initialize()
                await exercise_live_model(session, workspace)
                print("[smoke] Live invoke and follow-up passed", file=sys.stderr)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Exercise the already-active local model.")
    raise SystemExit(asyncio.run(main(live=parser.parse_args().live)))
