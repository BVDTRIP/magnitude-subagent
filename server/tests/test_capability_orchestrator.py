"""Tests for magnitude_subagent.capability_orchestrator and KV-cache-safe brief injection."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from magnitude_subagent.agent_runner import (
    AgentRunRequest,
    SessionStore,
    build_agent_config,
    run_agent_turn,
)
from magnitude_subagent.capability_orchestrator import (
    format_capability_brief,
    is_trivial_prompt,
    orchestrate_agent_turn,
)
from magnitude_subagent.codemode_client import CodemodeError


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("", True),
        ("   ", True),
        ("...", True),
        ("ok", True),
        ("okay!", True),
        ("ciao!", True),
        ("Grazie mille", False),  # 12 chars >= 12
        ("grazie!", True),
        ("ok grazie.", True),
        ("va bene!", True),
        ("perfetto;", True),
        ("tell me why", True),  # 11 chars < 12, no technical marker
        ("fix bug", False),
        ("run pytest", False),
        ("a.py", False),
        ("src/app", False),
        ("foo_bar", False),
        ("mcp", False),
        ("rea", False),
        ("explain python asyncio", False),
    ],
)
def test_is_trivial_prompt_skips_greetings_and_keeps_technical(
    message: str,
    expected: bool,
) -> None:
    assert is_trivial_prompt(message) is expected


def test_format_capability_brief_renders_mandate_skills_and_tools() -> None:
    assert format_capability_brief({}) == ""
    assert format_capability_brief({"skipped": True, "strategy": "direct"}) == ""

    result = {
        "skipped": False,
        "primaryDomain": "video",
        "strategy": "workflow",
        "shouldPlanFirst": True,
        "shouldDelegate": False,
        "ecosystemMandate": {
            "id": "impeccable-video",
            "routerTool": "video_route_pipeline",
            "rule": "Route through video_route_pipeline before editing timelines.",
        },
        "selectedSkills": [
            {"name": "skill-1", "canonicalId": "skill::one"},
            {"name": "skill-2", "canonicalId": "skill::two"},
            {"name": "skill-3", "canonicalId": "skill::three"},
            {"name": "skill-4", "canonicalId": "skill::four"},
        ],
        "selectedMcpTools": [
            {"canonicalId": "srv__tool1"},
            {"canonicalId": "srv__tool2"},
            {"canonicalId": "srv__tool3"},
            {"canonicalId": "srv__tool4"},
            {"canonicalId": "srv__tool5"},
            {"canonicalId": "srv__tool6"},
        ],
    }

    brief = format_capability_brief(result)
    assert brief.startswith("<capability_brief>\n")
    assert brief.endswith("\n</capability_brief>")
    assert "strategy: plan_first" in brief
    assert "domain: video" in brief
    assert (
        "mandate: impeccable-video (router: video_route_pipeline) — "
        "Route through video_route_pipeline before editing timelines."
    ) in brief
    assert (
        "skills: skill-1 (skill::one), skill-2 (skill::two), skill-3 (skill::three) "
        "— load via capability-wiki__read_skill or view_file"
    ) in brief
    assert "skill-4" not in brief
    assert (
        "mcp_tools: srv__tool1, srv__tool2, srv__tool3, srv__tool4, srv__tool5 "
        "— inspect with get_capability_details before execute"
    ) in brief
    assert "srv__tool6" not in brief

    # Verify router omission and alternate strategy mappings.
    delegate_brief = format_capability_brief(
        {
            "strategy": "delegate",
            "shouldDelegate": True,
            "ecosystemMandate": {
                "id": "rea-craft",
                "rule": "Analyze binary evidence before claiming behavior.",
            },
        }
    )
    assert "strategy: delegate" in delegate_brief
    assert "mandate: rea-craft — Analyze binary evidence before claiming behavior." in delegate_brief
    assert "(router:" not in delegate_brief

    discover_brief = format_capability_brief({"strategy": "discover_more"})
    assert "strategy: discover_more" in discover_brief


@pytest.mark.asyncio
async def test_orchestrate_agent_turn_trivial_makes_zero_http_calls() -> None:
    calls: list[dict[str, Any]] = []

    class SpyClient:
        async def orchestrate(self, payload: dict[str, Any], *, timeout: float = 2.2) -> dict[str, Any]:
            calls.append(payload)
            return {"strategy": "direct"}

    spy = SpyClient()
    assert await orchestrate_agent_turn("ciao!", mode="chat", client=spy) == ("", None)
    assert await orchestrate_agent_turn("ok grazie", mode="coding", workspace="C:\\repo", client=spy) == ("", None)
    assert await orchestrate_agent_turn("fix failing unit tests", mode="coding", client=spy, enabled=False) == ("", None)
    assert calls == []

    # Non-trivial prompt issues exactly one orchestrate call with expected surface & hints.
    brief, raw = await orchestrate_agent_turn(
        "fix failing unit tests",
        mode="coding",
        workspace="C:\\repo",
        client=spy,
    )
    assert len(calls) == 1
    assert calls[0] == {
        "task": "fix failing unit tests",
        "surface": "code",
        "workspaceHints": {"hasSourceRepo": True},
        "maxSkills": 3,
        "maxTools": 5,
    }
    assert "<capability_brief>" in brief
    assert raw == {"strategy": "direct"}


@pytest.mark.asyncio
async def test_orchestrate_agent_turn_fails_open_on_timeout_and_offline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class SlowClient:
        async def orchestrate(self, payload: dict[str, Any], *, timeout: float = 2.2) -> dict[str, Any]:
            await asyncio.sleep(0.2)
            return {"strategy": "direct"}

    class OfflineClient:
        async def orchestrate(self, payload: dict[str, Any], *, timeout: float = 2.2) -> dict[str, Any]:
            raise CodemodeError("codemode_unreachable", "connection refused")

    assert await orchestrate_agent_turn(
        "inspect auth module",
        mode="readonly",
        client=SlowClient(),
        timeout=0.02,
    ) == ("", None)

    assert await orchestrate_agent_turn(
        "inspect auth module",
        mode="readonly",
        client=OfflineClient(),
    ) == ("", None)

    # Non-loopback default client configuration also fails open without opening a socket.
    monkeypatch.setenv("MAGNITUDE_CODEMODE_URL", "https://evil.example.com")
    monkeypatch.delenv("MAGNITUDE_ALLOW_REMOTE", raising=False)
    assert await orchestrate_agent_turn(
        "inspect auth module",
        mode="readonly",
    ) == ("", None)


@pytest.mark.asyncio
async def test_run_agent_turn_injects_capability_brief_in_turn_prompt_not_system_instructions(
    tmp_path,
) -> None:
    seen_prompts: list[str] = []
    seen_system_instructions: list[str | None] = []

    class FakeResponse:
        @property
        async def tool_calls(self):
            if False:
                yield None

        async def text(self) -> str:
            return "Handled."

    class FakeAgent:
        def __init__(self, config):
            self.config = config
            self.conversation_id = "conv-brief-" + ("0" * 24)
            seen_system_instructions.append(config.system_instructions)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def chat(self, prompt: str):
            seen_prompts.append(prompt)
            return FakeResponse()

    store = SessionStore(tmp_path / "sessions")
    brief = "<capability_brief>\nstrategy: plan_first\ndomain: testing\n</capability_brief>"
    req = AgentRunRequest(
        prompt="fix test suite",
        model="m1",
        base_url="http://127.0.0.1:10100/inference/v1",
        workspace=str(tmp_path),
        mode="coding",
        system_instructions="Base system prompt.",
        capability_brief=brief,
        smart_routing=True,
    )
    prebuilt, _ = build_agent_config(req, store.save_dir)
    assert "<capability_brief>" not in (prebuilt.system_instructions or "")

    result = await run_agent_turn(req, store, agent_factory=FakeAgent, agent_config=prebuilt)
    assert result.text == "Handled."
    assert len(seen_system_instructions) == 1
    assert "<capability_brief>" not in (seen_system_instructions[0] or "")
    assert "Base system prompt." in (seen_system_instructions[0] or "")

    assert len(seen_prompts) == 1
    assert "<capability_brief>" in seen_prompts[0]
    assert "strategy: plan_first" in seen_prompts[0]
    assert seen_prompts[0].endswith("Current request:\nfix test suite")

    transcript = store.load_transcript("conv-brief-" + ("0" * 24))
    assert len(transcript) == 1
    assert transcript[0]["prompt"] == "fix test suite"
    assert transcript[0]["capability_brief_emitted"] is True

    # Without a capability brief, transcript does not emit capability_brief_emitted.
    req_plain = AgentRunRequest(
        prompt="follow up",
        model="m1",
        base_url="http://127.0.0.1:10100/inference/v1",
        workspace=str(tmp_path),
        mode="coding",
        conversation_id="conv-brief-" + ("0" * 24),
    )
    await run_agent_turn(req_plain, store, agent_factory=FakeAgent)
    transcript = store.load_transcript("conv-brief-" + ("0" * 24))
    assert len(transcript) == 2
    assert "capability_brief_emitted" not in transcript[1]
