"""End-to-end tests across a real MCP subprocess and its stdio transport."""

from __future__ import annotations

import sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest
from mcp import StdioServerParameters

# Resolve the standalone script by path so it works with pytest's console entry point.
script = Path(__file__).resolve().parents[1] / "scripts" / "smoke_mcp_e2e.py"
spec = spec_from_file_location("smoke_mcp_e2e", script)
assert spec is not None and spec.loader is not None
smoke = module_from_spec(spec)
spec.loader.exec_module(smoke)


@pytest.mark.asyncio
async def test_production_stdio_contract(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    async with smoke.connect(smoke.production_parameters(home, tmp_path)) as session:
        await smoke.check_contract(session)
        invalid = await smoke.call_tool(session, "magnitude_ast_preview", {
            "source": "x", "pattern": "x\ny",
        })
        assert invalid["error"] == "invalid_pattern"
        oversized = await smoke.call_tool(session, "magnitude_ast_preview", {
            "source": "x" * 8193, "pattern": "x",
        })
        assert oversized["error"] == "limit_exceeded"
        result = await smoke.call_tool(session, "magnitude_ast_preview", {
            "source": "f(1) # keep\n", "pattern": "f($VALUE)", "replacement": "g(1)",
        })
        assert result == {"status": "ok", "matches": [{"start": 0, "end": 4}], "preview": "g(1) # keep\n"}

        valid = await smoke.call_tool(session, "magnitude_validate_json_summary", {"candidate": '{"summary":"ready"}'})
        assert valid == {"status": "ok", "valid": True}
        invalid = await smoke.call_tool(session, "magnitude_validate_json_summary", {"candidate": '{"summary":"ready"}{}'})
        assert invalid == {"status": "ok", "valid": False}
        invalid = await smoke.call_tool(session, "magnitude_rtk_filter", {"output": "On branch main", "filter_name": "unknown"})
        assert invalid["error"] == "invalid_filter"
        invalid = await smoke.call_tool(session, "magnitude_plan_documentation", {"brief": ""})
        assert invalid["error"] == "invalid_request"
        inventory = await smoke.call_tool(session, "magnitude_ui_integrations", {})
        assert inventory["status"] == "ok"
        assert inventory["live_health_checked"] is False
        assert len(inventory["integrations"]) == 13
        assert {"codemode", "capability-wiki", "rizzo-flow"}.issubset(
            {item["id"] for item in inventory["integrations"]}
        )
        assert {item["id"] for item in inventory["integrations"] if item["state"] == "offline_only"} == {"bfcl", "capability-wiki", "rizzo-flow"}
        assert all(item["state"] == "unavailable" for item in inventory["integrations"] if item["id"] in {"pal", "deepagents", "mcp-agent"})


@pytest.mark.asyncio
async def test_stdio_status_pending_task_timeout_and_follow_up(tmp_path):
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(Path(__file__).with_name("stdio_fixture.py")), str(tmp_path)],
        cwd=tmp_path,
        env={"MAGNITUDE_HARNESS": "generic"},
    )
    async with smoke.connect(params) as session:
        await session.initialize()
        status = await smoke.call_tool(session, "magnitude_status", {})
        assert status["status"] == "ok"
        assert status["active_models"] == ["fixture-model"]
        assert status["default_model"] == "fixture-model"

        initial = await smoke.call_tool(
            session,
            "magnitude_invoke_subagent",
            {"prompt": "Benign first turn", "mode": "chat", "wait_seconds": 0},
        )
        assert initial["status"] == "running"
        pending = await smoke.call_tool(
            session, "magnitude_task_status", {"task_id": initial["task_id"], "wait_seconds": 0}
        )
        assert pending["status"] == "running"
        assert pending["task_id"] == initial["task_id"]

        with pytest.raises(TimeoutError, match=initial["task_id"]):
            await smoke.await_completed(session, pending, timeout=0.1)

        (tmp_path / "initial.ready").touch()
        initial = await smoke.await_completed(session, pending, timeout=5)
        assert initial["text"] == "initial: Benign first turn"
        assert initial["conversation_id"] == "d50c753a-a182-4adb-ac94-c3290b942747"

        follow_up = await smoke.call_tool(
            session,
            "magnitude_send_message",
            {
                "conversation_id": initial["conversation_id"],
                "message": "Benign second turn",
                "wait_seconds": 0,
            },
        )
        assert follow_up["status"] == "running", follow_up
        assert follow_up["task_id"] != initial["task_id"]
        (tmp_path / "follow-up.ready").touch()
        follow_up = await smoke.await_completed(session, follow_up, timeout=5)
        assert follow_up["text"] == "follow-up: Benign second turn"
        assert follow_up["conversation_id"] == initial["conversation_id"]
        assert follow_up["model"] == initial["model"] == "fixture-model"
