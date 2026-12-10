import json

import pytest

from magnitude_subagent.magnitude_client import MagnitudeClient, MagnitudeError
from magnitude_subagent.typed_planner import make_documentation_plan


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
