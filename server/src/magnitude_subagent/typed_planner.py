"""One opt-in Pydantic AI documentation outline, with no executable capabilities."""

from __future__ import annotations

import asyncio
from importlib.util import find_spec
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from magnitude_subagent.magnitude_client import MagnitudeClient, MagnitudeError

MAX_BRIEF_CHARS = 4_000
OutlineText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]


class DocumentationPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    goal: OutlineText
    steps: list[OutlineText] = Field(min_length=1, max_length=6)


def validate_planner_request(client: MagnitudeClient, brief: str) -> str:
    if len(brief) > MAX_BRIEF_CHARS or not brief.strip():
        raise MagnitudeError("invalid_request", "Provide a documentation brief of 1–4000 characters.")
    if not client.uses_local_cli:
        raise MagnitudeError("planner_requires_loopback", "Documentation planning requires a local Magnitude endpoint.")
    return client.validate_text_endpoint()


def require_planner_extra() -> None:
    if find_spec('pydantic_ai') is None or find_spec('openai') is None:
        raise MagnitudeError('planner_unavailable', 'Install the optional planner extra to use documentation planning.')


async def make_documentation_plan(client: MagnitudeClient, model: str, brief: str) -> DocumentationPlan:
    plan, _ = await _make_documentation_plan(client, model, brief, allow_tool=False)
    return plan


async def make_documentation_plan_with_word_count(client: MagnitudeClient, model: str, brief: str) -> tuple[DocumentationPlan, int]:
    """Opt-in variant exposing one bounded, deterministic brief word-count tool."""
    plan, count = await _make_documentation_plan(client, model, brief, allow_tool=True)
    if count is None:
        raise MagnitudeError("planner_tool_missing", "The model did not execute the requested word-count tool.")
    return plan, count


async def _make_documentation_plan(
    client: MagnitudeClient, model: str, brief: str, *, allow_tool: bool,
) -> tuple[DocumentationPlan, int | None]:
    base_url = validate_planner_request(client, brief)
    try:
        import pydantic_ai
        import httpx
        from openai import AsyncOpenAI
        from pydantic_ai import Agent, NativeOutput, UsageLimits
        from pydantic_ai.messages import ToolReturnPart
        from pydantic_ai.models.openai import OpenAIChatModel
        from pydantic_ai.profiles.openai import OpenAIModelProfile
        from pydantic_ai.providers.openai import OpenAIProvider
    except ModuleNotFoundError as exc:
        if exc.name != "pydantic_ai":
            raise MagnitudeError("planner_unavailable", "The planner extra is missing or incomplete.") from None
        raise MagnitudeError("planner_unavailable", "Install the optional planner extra to use documentation planning.") from None

    # Pydantic AI exposes this supported switch for host applications that own stdout/stderr.
    # Avoid changing process environment, which can race with unrelated async tasks.
    pydantic_ai.BANNER_ENABLED = False

    async def local_request(request: httpx.Request) -> None:
        # Never pass cloud configuration or fallback credentials to Magnitude.
        for name in ("OpenAI-Organization", "OpenAI-Project", "Authorization"):
            request.headers.pop(name, None)
        if client.api_key:
            request.headers["Authorization"] = f"Bearer {client.api_key}"

    try:
        async with asyncio.timeout(client.timeout), httpx.AsyncClient(
            timeout=client.timeout, trust_env=False, follow_redirects=False,
            event_hooks={"request": [local_request]},
        ) as transport:
            openai = AsyncOpenAI(base_url=base_url, api_key="local-placeholder", max_retries=0, http_client=transport)
            llm = OpenAIChatModel(
                model, provider=OpenAIProvider(openai_client=openai),
                profile=OpenAIModelProfile(
                    supports_json_schema_output=True, supports_tools=allow_tool,
                    openai_chat_supports_max_completion_tokens=False,
                ),
            )
            model_settings = {"max_tokens": 640, "extra_body": {"chat_template_kwargs": {"enable_thinking": False}}}
            instructions = (
                "Return only a documentation outline for the supplied brief: a short goal and one to six "
                "ordered edits described in plain text. Propose only documentation changes. Do not write "
                "commands, code, operational attack instructions, or claim any edits were applied. "
                "If the brief is outside documentation scope, state that in the goal and suggest "
                "providing a documentation-only brief as the sole step."
            )

            count = None
            if allow_tool:
                # Keep function tools and native JSON output on separate requests: many local
                # OpenAI-compatible servers reject requests containing both fields.
                tool_agent = Agent(
                    llm,
                    instructions="Call count_brief_words exactly once with the supplied brief unchanged, then finish.",
                    tools=[count_brief_words], retries=1,
                )
                tool_result = await tool_agent.run(
                    brief,
                    usage_limits=UsageLimits(request_limit=3, tool_calls_limit=1),
                    model_settings=model_settings,
                )
                count = next((
                    part.content for message in tool_result.all_messages() for part in message.parts
                    if isinstance(part, ToolReturnPart) and part.tool_name == "count_brief_words"
                    and type(part.content) is int
                ), None)
                if count is None:
                    raise MagnitudeError("planner_tool_missing", "The model did not execute the requested word-count tool.")
                final_prompt = (
                    f"Documentation brief (verbatim):\n{brief}\n\n"
                    f"Verified word count from the local tool: {count}. This describes the brief and does not set an output length."
                )
            else:
                final_prompt = brief

            plan_agent = Agent(
                llm,
                output_type=NativeOutput(DocumentationPlan, strict=allow_tool),
                instructions=instructions,
                retries=0,
            )
            result = await plan_agent.run(
                final_prompt,
                usage_limits=UsageLimits(request_limit=1, tool_calls_limit=0),
                model_settings=model_settings,
            )
            return result.output, count if allow_tool else None
    except MagnitudeError:
        raise
    except Exception:
        raise MagnitudeError("planner_failed", "The local model did not return a valid documentation outline.") from None


def count_brief_words(text: Annotated[str, StringConstraints(strict=True, max_length=MAX_BRIEF_CHARS)]) -> int:
    """Count words in bounded input; performs no I/O and changes no state."""
    return len(text.split())
