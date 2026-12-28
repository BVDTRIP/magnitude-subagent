"""Contracts for narrowing the SDK child-role registry and preserving it on resume."""
import json
from unittest.mock import AsyncMock

import pytest
from google.antigravity import types

from magnitude_subagent.agent_runner import AgentRunRequest, SessionStore, build_agent_config, run_agent_turn
from magnitude_subagent.magnitude_client import MagnitudeClient
from magnitude_subagent.main import create_server
from magnitude_subagent.task_manager import TaskManager

BASE = "http://127.0.0.1:10100/inference/v1"


def request(tmp_path, **kwargs):
    return AgentRunRequest(prompt="review", model="m1", base_url=BASE,
                           workspace=str(tmp_path), **kwargs)


def test_reviewer_only_registry(tmp_path):
    cfg, _ = build_agent_config(request(tmp_path, enable_subagents=True,
                                        subagent_roles=["reviewer"]), tmp_path / "sessions")
    assert [child.name for child in cfg.subagents] == ["reviewer"]
    assert cfg.capabilities.allowed_subagents == ["reviewer"]
    assert cfg.subagents[0].capabilities.allowed_subagents == ["reviewer"]
    assert types.BuiltinTools.EDIT_FILE not in cfg.subagents[0].capabilities.enabled_tools
    assert types.BuiltinTools.RUN_COMMAND not in cfg.subagents[0].capabilities.enabled_tools


def test_coder_and_reviewer_keep_distinct_permissions(tmp_path):
    cfg, _ = build_agent_config(request(tmp_path, enable_subagents=True,
                                        subagent_roles=["coder", "reviewer"]), tmp_path / "sessions")
    roles = {child.name: child.capabilities for child in cfg.subagents}
    assert set(roles) == {"reviewer", "coder"}
    assert set(cfg.capabilities.allowed_subagents) == set(roles)
    assert roles["reviewer"].allowed_subagents == ["reviewer"]
    assert set(roles["coder"].allowed_subagents) == set(roles)
    assert types.BuiltinTools.EDIT_FILE not in roles["reviewer"].enabled_tools
    assert types.BuiltinTools.EDIT_FILE in roles["coder"].enabled_tools
    assert types.BuiltinTools.RUN_COMMAND not in roles["coder"].enabled_tools


@pytest.mark.parametrize("role,expected_instruction", [
    ("planner", "implementation plan"),
    ("qa", "acceptance criteria"),
])
def test_opt_in_role_uses_specialized_read_only_sdk_config(tmp_path, role, expected_instruction):
    cfg, _ = build_agent_config(
        request(tmp_path, enable_subagents=True, subagent_roles=[role, "coder"], allow_shell=True),
        tmp_path / "sessions",
    )
    roles = {child.name: child for child in cfg.subagents}
    assert set(roles) == {role, "coder"}
    assert expected_instruction in roles[role].system_instructions
    assert set(roles[role].capabilities.allowed_subagents) == {role}
    tools = roles[role].capabilities.enabled_tools
    assert types.BuiltinTools.VIEW_FILE in tools
    assert types.BuiltinTools.CREATE_FILE not in tools
    assert types.BuiltinTools.EDIT_FILE not in tools
    assert types.BuiltinTools.RUN_COMMAND not in tools
    assert types.BuiltinTools.RUN_COMMAND in roles["coder"].capabilities.enabled_tools


def test_legacy_default_registry_keeps_existing_roles(tmp_path):
    cfg, _ = build_agent_config(
        request(tmp_path, enable_subagents=True), tmp_path / "sessions",
    )
    assert [child.name for child in cfg.subagents] == ["researcher", "reviewer", "coder"]


@pytest.mark.parametrize("mode,enabled,roles", [
    ("readonly", True, ["coder"]), ("chat", True, ["coder"]),
    ("coding", True, ["unknown"]), ("coding", True, []),
    ("coding", True, ["reviewer", "reviewer"]), ("coding", False, ["reviewer"]),
    ("coding", True, "reviewer"), ("coding", True, [None]),
])
def test_invalid_role_selection_rejected(tmp_path, mode, enabled, roles):
    with pytest.raises(ValueError, match="subagent_roles"):
        build_agent_config(request(tmp_path, mode=mode, enable_subagents=enabled,
                                   subagent_roles=roles), tmp_path / "sessions")


def test_depth_one_preserves_no_nested_delegation(tmp_path):
    cfg, _ = build_agent_config(request(tmp_path, enable_subagents=True,
                                        subagent_roles=["reviewer"], max_subagent_depth=1),
                                tmp_path / "sessions")
    child = cfg.subagents[0].capabilities
    assert child.allowed_subagents is None
    assert types.BuiltinTools.INVOKE_SUBAGENT not in child.enabled_tools


def payload(result):
    if isinstance(result, tuple) and len(result) == 2:
        return result[1]
    if isinstance(result, dict):
        return result
    if isinstance(result, list):
        return json.loads(result[0].text)
    return json.loads(result.content[0].text)


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["reviewer", "planner", "qa", "architect", "verifier"])
async def test_mcp_roles_persist_and_resume_without_widening(tmp_path, role):
    store = SessionStore(tmp_path / "sessions")
    observed = []

    class Response:
        @property
        async def tool_calls(self):
            for item in ():
                yield item

        async def text(self):
            return "Reviewed."

    class FixtureAgent:
        def __init__(self, config):
            self.conversation_id = "11111111-2222-3333-4444-555555555555"
            observed.append(config)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def chat(self, prompt):
            return Response()

    async def runner(req):
        return await run_agent_turn(req, store, agent_factory=FixtureAgent)

    client = MagnitudeClient(base_url=BASE)
    client.resolve_model = AsyncMock(return_value="m1")
    client.get_active_models = AsyncMock(return_value=["m1"])
    server = create_server(magnitude_client=client, task_manager=TaskManager(max_concurrent=1),
                           session_store=store, runner=runner)
    initial = payload(await server.call_tool("magnitude_invoke_subagent", {
        "prompt": "review", "mode": "readonly", "workspace": str(tmp_path),
        "enable_subagents": True, "subagent_roles": [role], "wait_seconds": 5}))
    assert initial["status"] == "completed"
    assert store.load_metadata("11111111-2222-3333-4444-555555555555")["subagent_roles"] == [role]
    resumed = payload(await server.call_tool("magnitude_send_message", {
        "conversation_id": "11111111-2222-3333-4444-555555555555", "message": "continue", "wait_seconds": 5}))
    assert resumed["status"] == "completed", resumed
    assert len(observed) == 2
    for cfg in observed:
        assert cfg.capabilities.allowed_subagents == [role]
        assert [child.name for child in cfg.subagents] == [role]
    corrupted = store.load_metadata("11111111-2222-3333-4444-555555555555")
    corrupted["subagent_roles"] = ["coder"]
    store.save_metadata("11111111-2222-3333-4444-555555555555", corrupted)
    rejected = payload(await server.call_tool("magnitude_send_message", {
        "conversation_id": "11111111-2222-3333-4444-555555555555", "message": "continue", "wait_seconds": 5}))
    assert rejected["status"] == "error"
    assert len(observed) == 2


def test_full_profile_selected_role_uses_sdk_default_behavior(tmp_path):
    cfg, _ = build_agent_config(request(tmp_path, profile="full", mode="readonly",
                                        enable_subagents=True, subagent_roles=["reviewer"]),
                                tmp_path / "sessions")
    assert cfg.subagents[0].capabilities.agent_behavior == types.AgentBehavior.AUTONOMOUS
    assert cfg.capabilities.allowed_subagents == ["reviewer"]


def test_architect_and_verifier_roles_are_strictly_readonly(tmp_path):
    cfg, _ = build_agent_config(
        request(
            tmp_path,
            mode="coding",
            allow_shell=True,
            allow_web=True,
            enable_subagents=True,
            max_subagent_depth=3,
            subagent_roles=["architect", "coder", "verifier"],
        ),
        tmp_path / "sessions",
    )
    roles = {child.name: child for child in cfg.subagents}
    assert set(roles) == {"architect", "coder", "verifier"}
    assert set(cfg.capabilities.allowed_subagents) == {"architect", "coder", "verifier"}

    for role_name in ("architect", "verifier"):
        caps = roles[role_name].capabilities
        tools = set(caps.enabled_tools or [])
        assert types.BuiltinTools.VIEW_FILE in tools
        assert types.BuiltinTools.CREATE_FILE not in tools
        assert types.BuiltinTools.EDIT_FILE not in tools
        assert types.BuiltinTools.RUN_COMMAND not in tools
        assert caps.run_command_config is None
        assert caps.allowed_subagents is not None
        assert "coder" not in caps.allowed_subagents
        assert set(caps.allowed_subagents) == {"architect", "verifier"}

    coder_tools = set(roles["coder"].capabilities.enabled_tools or [])
    assert types.BuiltinTools.EDIT_FILE in coder_tools
    assert types.BuiltinTools.RUN_COMMAND in coder_tools
    assert set(roles["coder"].capabilities.allowed_subagents) == {"architect", "coder", "verifier"}


def test_default_subagent_roles_preserve_existing_behavior(tmp_path):
    cfg, _ = build_agent_config(
        request(
            tmp_path,
            mode="coding",
            enable_subagents=True,
            subagent_roles=None,
        ),
        tmp_path / "sessions",
    )
    names = [child.name for child in cfg.subagents]
    assert names == ["researcher", "reviewer", "coder"]
    assert "architect" not in names
    assert "verifier" not in names

