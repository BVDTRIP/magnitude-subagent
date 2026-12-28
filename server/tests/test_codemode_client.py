"""Tests for magnitude_subagent.codemode_client."""

from __future__ import annotations

import json

import httpx
import pytest

from magnitude_subagent.codemode_client import (
    CodemodeClient,
    CodemodeError,
    validate_loopback_url,
)


def test_validate_loopback_url_rejects_remote_by_default() -> None:
    with pytest.raises(CodemodeError) as exc:
        validate_loopback_url("http://169.254.169.254:4319")
    assert exc.value.code == "remote_endpoint_forbidden"

    with pytest.raises(CodemodeError) as exc_domain:
        validate_loopback_url("https://codemode.example.com/api")
    assert exc_domain.value.code == "remote_endpoint_forbidden"

    assert validate_loopback_url("http://127.0.0.1:4319") == "http://127.0.0.1:4319"
    assert validate_loopback_url("http://localhost:4319/") == "http://localhost:4319"
    assert validate_loopback_url("http://[::1]:4319") == "http://[::1]:4319"

    assert (
        validate_loopback_url("http://169.254.169.254:4319", allow_remote=True)
        == "http://169.254.169.254:4319"
    )
    assert (
        validate_loopback_url("https://codemode.example.com/api/", allow_remote=True)
        == "https://codemode.example.com/api"
    )


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://user@127.0.0.1:4319",
        "http://user:pass@127.0.0.1:4319",
        "http://127.0.0.1:4319?a=1",
        "http://127.0.0.1:4319?",
        "http://127.0.0.1:4319#frag",
        "http://127.0.0.1:4319#",
        "ftp://127.0.0.1:4319",
        "",
        "not-a-url",
        "http://127.0.0.1:99999",
    ],
)
def test_validate_loopback_url_rejects_userinfo_query_fragment(bad_url: str) -> None:
    with pytest.raises(CodemodeError) as exc:
        validate_loopback_url(bad_url)
    assert exc.value.code == "invalid_endpoint"


def test_codemode_client_reads_env_and_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MAGNITUDE_CODEMODE_URL", raising=False)
    monkeypatch.delenv("MAGNITUDE_CODEMODE_TOKEN", raising=False)
    monkeypatch.delenv("MAGNITUDE_ALLOW_REMOTE", raising=False)

    default_client = CodemodeClient()
    assert default_client.base_url == "http://127.0.0.1:4319"

    monkeypatch.setenv("MAGNITUDE_CODEMODE_URL", "http://10.0.0.5:4319")
    with pytest.raises(CodemodeError) as exc:
        CodemodeClient()
    assert exc.value.code == "remote_endpoint_forbidden"

    monkeypatch.setenv("MAGNITUDE_ALLOW_REMOTE", "true")
    remote_client = CodemodeClient()
    assert remote_client.base_url == "http://10.0.0.5:4319"

    with pytest.raises(CodemodeError) as exc_explicit:
        CodemodeClient(allow_remote=False)
    assert exc_explicit.value.code == "remote_endpoint_forbidden"


@pytest.mark.asyncio
async def test_health_returns_json_and_disables_env_proxy(
    respx_mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:9")

    route = respx_mock.get("http://127.0.0.1:4319/health").respond(
        200, json={"status": "ok", "version": "1.0"}
    )
    client = CodemodeClient()
    http_client = client._make_http_client(timeout=2.0)
    try:
        assert http_client.trust_env is False
        assert http_client.follow_redirects is False
    finally:
        await http_client.aclose()

    data = await client.health()
    assert route.called
    assert data == {"status": "ok", "version": "1.0"}


@pytest.mark.asyncio
async def test_orchestrate_sends_bearer_token_and_returns_json(
    respx_mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MAGNITUDE_CODEMODE_TOKEN", "env-secret-token")

    route = respx_mock.post("http://127.0.0.1:4319/orchestrate").respond(
        200,
        json={"plan": ["search_capabilities"], "confidence": 0.92},
    )
    client = CodemodeClient()
    result = await client.orchestrate({"goal": "inspect repo", "mode": "readonly"})

    assert route.called
    request = route.calls.last.request
    assert request.headers["Authorization"] == "Bearer env-secret-token"
    assert json.loads(request.content) == {"goal": "inspect repo", "mode": "readonly"}
    assert result == {"plan": ["search_capabilities"], "confidence": 0.92}


@pytest.mark.asyncio
async def test_call_mcp_tool_posts_jsonrpc_and_parses_result(respx_mock) -> None:
    # 1) application/json with structuredContent
    json_route = respx_mock.post("http://127.0.0.1:4319/mcp").respond(
        200,
        headers={"Content-Type": "application/json"},
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "structuredContent": {"matches": [{"id": "git__status"}]},
                "content": [{"type": "text", "text": "fallback"}],
            },
        },
    )

    client = CodemodeClient(auth_token="tok-123")
    structured = await client.call_mcp_tool("search_capabilities", {"query": "git"})
    assert structured == {"matches": [{"id": "git__status"}]}

    req = json_route.calls.last.request
    assert req.headers["Authorization"] == "Bearer tok-123"
    assert "application/json" in req.headers["Accept"]
    assert "text/event-stream" in req.headers["Accept"]
    sent = json.loads(req.content)
    assert sent["jsonrpc"] == "2.0"
    assert sent["method"] == "tools/call"
    assert sent["params"] == {"name": "search_capabilities", "arguments": {"query": "git"}}

    # 2) text/event-stream SSE with JSON text content
    sse_payload = (
        "event: message\n"
        'data: {"jsonrpc":"2.0","method":"notifications/progress","params":{"progress":1}}\n\n'
        "event: message\n"
        'data: {"jsonrpc":"2.0","id":2,"result":{"content":[{"type":"text","text":"{\\"status\\":\\"COMPLETED\\",\\"count\\":2}"}]}}\n\n'
    )
    respx_mock.post("http://127.0.0.1:4319/mcp").respond(
        200,
        headers={"Content-Type": "text/event-stream; charset=utf-8"},
        text=sse_payload,
    )
    sse_result = await client.call_mcp_tool("get_execution_status", {"execution_id": "e1"})
    assert sse_result == {"status": "COMPLETED", "count": 2}


@pytest.mark.asyncio
async def test_call_mcp_tool_raises_on_jsonrpc_error_and_is_error(respx_mock) -> None:
    client = CodemodeClient()

    respx_mock.post("http://127.0.0.1:4319/mcp").respond(
        200,
        json={"jsonrpc": "2.0", "id": 1, "error": {"code": -32601, "message": "Method not found"}},
    )
    with pytest.raises(CodemodeError) as exc_rpc:
        await client.call_mcp_tool("missing", {})
    assert exc_rpc.value.code == "mcp_rpc_error"

    respx_mock.post("http://127.0.0.1:4319/mcp").respond(
        200,
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "result": {
                "isError": True,
                "content": [{"type": "text", "text": "policy denied"}],
            },
        },
    )
    with pytest.raises(CodemodeError) as exc_tool:
        await client.call_mcp_tool("execute", {"mode": "single"})
    assert exc_tool.value.code == "mcp_tool_error"
    assert "policy denied" in exc_tool.value.detail


@pytest.mark.asyncio
async def test_codemode_client_http_and_transport_errors(respx_mock) -> None:
    client = CodemodeClient()

    respx_mock.get("http://127.0.0.1:4319/health").mock(
        side_effect=httpx.ConnectError("refused")
    )
    with pytest.raises(CodemodeError) as exc_conn:
        await client.health()
    assert exc_conn.value.code == "codemode_unreachable"

    respx_mock.post("http://127.0.0.1:4319/orchestrate").respond(
        503, text="service unavailable"
    )
    with pytest.raises(CodemodeError) as exc_http:
        await client.orchestrate({"goal": "x"})
    assert exc_http.value.code == "codemode_http_error"

    respx_mock.post("http://127.0.0.1:4319/orchestrate").respond(
        302, headers={"Location": "http://169.254.169.254/latest/meta-data"}
    )
    with pytest.raises(CodemodeError) as exc_redirect:
        await client.orchestrate({"goal": "x"})
    assert exc_redirect.value.code == "codemode_http_error"


@pytest.mark.asyncio
async def test_sse_rejects_mismatched_id_and_allows_id_none_error(respx_mock) -> None:
    client = CodemodeClient(auth_token="   ")
    assert client._headers() == {}

    respx_mock.post("http://127.0.0.1:4319/mcp").respond(
        200,
        headers={"Content-Type": "text/event-stream"},
        text='event: message\ndata: {"jsonrpc":"2.0","id":999,"result":{"ok":true}}\n\n',
    )
    with pytest.raises(CodemodeError) as exc_mismatch:
        await client.call_mcp_tool("search_capabilities", {"query": "git"})
    assert exc_mismatch.value.code == "invalid_response"

    respx_mock.post("http://127.0.0.1:4319/mcp").respond(
        200,
        headers={"Content-Type": "text/event-stream"},
        text='event: message\ndata: {"jsonrpc":"2.0","id":null,"error":{"code":-32600,"message":"Invalid Request"}}\n\n',
    )
    with pytest.raises(CodemodeError) as exc_null_err:
        await client.call_mcp_tool("search_capabilities", {"query": "git"})
    assert exc_null_err.value.code == "mcp_rpc_error"
