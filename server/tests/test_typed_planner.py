import json

import pytest

from magnitude_subagent.magnitude_client import MagnitudeClient, MagnitudeError
from magnitude_subagent.typed_planner import make_documentation_plan, make_documentation_plan_with_word_count


async def test_planner_rejects_nonlocal_endpoint_even_when_remote_is_enabled(monkeypatch):
    monkeypatch.setenv("MAGNITUDE_ALLOW_REMOTE", "1")
    client = MagnitudeClient(base_url="https://example.test/inference/v1")
    with pytest.raises(MagnitudeError, match="planner_requires_loopback"):
        await make_documentation_plan(client, "ready", "Clarify the README")


@pytest.mark.parametrize("steps", [["Describe the settings"], []])
async def test_planner_uses_real_native_output_without_tools(monkeypatch, steps):
    pytest.importorskip("pydantic_ai")
    import httpx

    monkeypatch.setattr("magnitude_subagent.magnitude_client.getproxies", lambda: {})
    requests = []

    def reply(request):
        requests.append(request)
        body = json.loads(request.content)
        assert request.url.path == "/inference/v1/chat/completions"
        assert request.headers.get("authorization") is None
        assert body["response_format"]["type"] == "json_schema"
        assert "tools" not in body
        assert "tool_choice" not in body
        return httpx.Response(200, json={
            "id": "planner-test", "object": "chat.completion", "created": 0,
            "model": "ready", "choices": [{
                "index": 0, "finish_reason": "stop", "message": {
                    "role": "assistant", "content": json.dumps({"goal": "Improve README", "steps": steps}),
                },
            }],
        })

    class MockAsyncClient(httpx.AsyncClient):
        def __init__(self, **kw):
            super().__init__(transport=httpx.MockTransport(reply), **kw)

    monkeypatch.setattr(httpx, "AsyncClient", MockAsyncClient)
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1", api_key="")
    if steps:
        plan = await make_documentation_plan(client, "ready", "Clarify the README")
        assert plan.model_dump() == {"goal": "Improve README", "steps": steps}
    else:
        with pytest.raises(MagnitudeError, match="planner_failed"):
            await make_documentation_plan(client, "ready", "Clarify the README")
    assert len(requests) == 1


async def test_opt_in_planner_uses_strict_schema_and_bounded_pure_data_tool(monkeypatch):
    pydantic_ai = pytest.importorskip("pydantic_ai")
    monkeypatch.setattr(pydantic_ai, "BANNER_ENABLED", True)
    import httpx

    monkeypatch.setattr("magnitude_subagent.magnitude_client.getproxies", lambda: {})
    requests = []

    def reply(request):
        body = json.loads(request.content)
        requests.append(body)
        if len(requests) == 1:
            assert "response_format" not in body
            assert body["tools"][0]["function"]["name"] == "count_brief_words"
            assert body["tools"][0]["function"]["strict"] is True
            schema = body["tools"][0]["function"]["parameters"]
            assert schema["additionalProperties"] is False
            assert schema["properties"]["text"]["maxLength"] == 4_000
            return httpx.Response(200, json={
                "id": "planner-tool", "object": "chat.completion", "created": 0, "model": "ready",
                "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
                    "role": "assistant", "content": None, "tool_calls": [{
                        "id": "call-count", "type": "function", "function": {
                            "name": "count_brief_words", "arguments": '{"text":"Clarify the README"}',
                        },
                    }],
                }}],
            })
        if len(requests) == 2:
            assert "response_format" not in body
            tool_message = next(m for m in body["messages"] if m.get("role") == "tool")
            assert tool_message["content"] == "3"
            tool_call = next(tc for m in body["messages"] for tc in m.get("tool_calls", []))
            assert json.loads(tool_call["function"]["arguments"])["text"] == "Clarify the README"
            return httpx.Response(200, json={
                "id": "planner-tool-finished", "object": "chat.completion", "created": 0, "model": "ready",
                "choices": [{"index": 0, "finish_reason": "stop", "message": {
                    "role": "assistant", "content": "Counted the supplied brief.",
                }}],
            })
        assert "tools" not in body
        assert body["response_format"]["json_schema"]["strict"] is True
        assert "Verified word count from the local tool: 3" in body["messages"][-1]["content"]
        assert "does not set an output length" in body["messages"][-1]["content"]
        return httpx.Response(200, json={
            "id": "planner-final", "object": "chat.completion", "created": 0, "model": "ready",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {
                "role": "assistant", "content": json.dumps({"goal": "Improve README", "steps": ["Clarify settings"]}),
            }}],
        })

    class MockAsyncClient(httpx.AsyncClient):
        def __init__(self, **kw):
            super().__init__(transport=httpx.MockTransport(reply), **kw)

    monkeypatch.setattr(httpx, "AsyncClient", MockAsyncClient)
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1", api_key="")
    plan, count = await make_documentation_plan_with_word_count(client, "ready", "Clarify the README")
    assert count == 3
    assert plan.model_dump() == {"goal": "Improve README", "steps": ["Clarify settings"]}
    assert len(requests) == 3
    assert pydantic_ai.BANNER_ENABLED is False


async def test_opt_in_planner_rejects_invalid_tool_arguments_without_unbounded_retry(monkeypatch):
    pytest.importorskip("pydantic_ai")
    import httpx

    monkeypatch.setattr("magnitude_subagent.magnitude_client.getproxies", lambda: {})
    requests = []

    def reply(request):
        body = json.loads(request.content)
        requests.append(body)
        assert "response_format" not in body
        assert body["tools"]
        return httpx.Response(200, json={
            "id": f"planner-invalid-{len(requests)}", "object": "chat.completion", "created": 0, "model": "ready",
            "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
                "role": "assistant", "content": None, "tool_calls": [{
                    "id": f"call-invalid-{len(requests)}", "type": "function", "function": {
                        "name": "count_brief_words", "arguments": '{"text":42}',
                    },
                }],
            }}],
        })

    class MockAsyncClient(httpx.AsyncClient):
        def __init__(self, **kw):
            super().__init__(transport=httpx.MockTransport(reply), **kw)

    monkeypatch.setattr(httpx, "AsyncClient", MockAsyncClient)
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1", api_key="")
    with pytest.raises(MagnitudeError, match="planner_failed"):
        await make_documentation_plan_with_word_count(client, "ready", "Clarify the README")
    assert len(requests) == 2


async def test_missing_tool_preserves_error_code(monkeypatch):
    pytest.importorskip("pydantic_ai")
    import httpx

    monkeypatch.setattr("magnitude_subagent.magnitude_client.getproxies", lambda: {})

    def reply(request):
        return httpx.Response(200, json={
            "id": "planner-no-tool", "object": "chat.completion", "created": 0, "model": "ready",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {
                "role": "assistant", "content": "Skipped the tool.",
            }}],
        })

    class MockAsyncClient(httpx.AsyncClient):
        def __init__(self, **kw):
            super().__init__(transport=httpx.MockTransport(reply), **kw)

    monkeypatch.setattr(httpx, "AsyncClient", MockAsyncClient)
    client = MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1", api_key="")
    with pytest.raises(MagnitudeError) as caught:
        await make_documentation_plan_with_word_count(client, "ready", "Clarify the README")
    assert caught.value.code == "planner_tool_missing"
