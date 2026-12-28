"""Loopback-first async HTTP/MCP client for the local Codemode daemon."""

from __future__ import annotations

import itertools
import json
import os
from typing import Any
from urllib.parse import urlparse

import httpx


DEFAULT_CODEMODE_URL = "http://127.0.0.1:4319"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class CodemodeError(RuntimeError):
    """Typed error raised by Codemode loopback client operations."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


def validate_loopback_url(url: str, *, allow_remote: bool = False) -> str:
    """Validate and normalize a Codemode endpoint URL, failing closed on non-loopback hosts."""
    if not isinstance(url, str):
        raise CodemodeError("invalid_endpoint", "Codemode URL must be a string.")
    candidate = url.strip()
    if not candidate or any(ch.isspace() for ch in candidate):
        raise CodemodeError("invalid_endpoint", f"Invalid Codemode endpoint URL: '{url}'.")

    parsed = urlparse(candidate)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise CodemodeError("invalid_endpoint", f"Invalid Codemode endpoint URL: '{url}'.")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise CodemodeError("invalid_endpoint", "Codemode endpoint URL must not include userinfo.")
    if parsed.params or ";" in candidate:
        raise CodemodeError("invalid_endpoint", "Codemode endpoint URL must not include path parameters.")
    if parsed.query or "?" in candidate:
        raise CodemodeError("invalid_endpoint", "Codemode endpoint URL must not include a query string.")
    if parsed.fragment or "#" in candidate:
        raise CodemodeError("invalid_endpoint", "Codemode endpoint URL must not include a fragment.")

    try:
        port = parsed.port
        if port is not None and not (1 <= port <= 65535):
            raise ValueError("port out of range")
        parsed_httpx = httpx.URL(candidate)
    except (ValueError, httpx.InvalidURL):
        raise CodemodeError("invalid_endpoint", f"Malformed Codemode endpoint URL: '{url}'.") from None

    host = parsed.hostname.lower()
    httpx_host = (parsed_httpx.host or "").lower()
    if parsed_httpx.scheme != parsed.scheme.lower() or httpx_host != host:
        raise CodemodeError("invalid_endpoint", f"Malformed Codemode endpoint URL: '{url}'.")

    if not allow_remote and (host not in _LOOPBACK_HOSTS or httpx_host not in _LOOPBACK_HOSTS):
        raise CodemodeError(
            "remote_endpoint_forbidden",
            f"Refusing non-loopback Codemode URL '{url}'. "
            "Set MAGNITUDE_ALLOW_REMOTE=1 to allow remote Codemode endpoints.",
        )
    return candidate.rstrip("/")


def _env_flag_enabled(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes")


def _parse_sse_jsonrpc(body: str, request_id: int) -> dict[str, Any]:
    """Extract the matching (or final) JSON-RPC object from an SSE response stream."""
    events: list[dict[str, Any]] = []
    data_lines: list[str] = []

    def _flush_event() -> None:
        if not data_lines:
            return
        payload = "\n".join(data_lines).strip()
        data_lines.clear()
        if not payload or payload == "[DONE]":
            return
        try:
            parsed = json.loads(payload)
        except json.JSONDecodeError:
            return
        if isinstance(parsed, dict):
            events.append(parsed)

    for raw_line in body.splitlines():
        line = raw_line.rstrip("\r")
        if line == "":
            _flush_event()
            continue
        if line.startswith(":"):
            continue
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip(" "))
    _flush_event()

    for event in reversed(events):
        if event.get("id") == request_id and ("result" in event or "error" in event):
            return event
    for event in reversed(events):
        if event.get("id") is None and "error" in event:
            return event
    raise CodemodeError("invalid_response", "SSE response did not contain a valid JSON-RPC payload.")


def _extract_error_text(result: dict[str, Any]) -> str:
    content = result.get("content")
    if isinstance(content, list):
        parts = [
            item["text"]
            for item in content
            if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str)
        ]
        if parts:
            return "\n".join(parts)
    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        return json.dumps(structured)
    return "MCP tool returned isError=true."


def _unwrap_mcp_result(rpc_msg: dict[str, Any]) -> dict[str, Any]:
    if "error" in rpc_msg and rpc_msg["error"] is not None:
        err = rpc_msg["error"]
        if isinstance(err, dict):
            code = err.get("code", "unknown")
            message = err.get("message", "JSON-RPC error")
            raise CodemodeError("mcp_rpc_error", f"JSON-RPC error ({code}): {message}")
        raise CodemodeError("mcp_rpc_error", f"JSON-RPC error: {err}")

    result = rpc_msg.get("result")
    if not isinstance(result, dict):
        raise CodemodeError("invalid_response", "MCP response missing object 'result'.")

    if result.get("isError"):
        raise CodemodeError("mcp_tool_error", _extract_error_text(result))

    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        return structured

    content = result.get("content")
    if isinstance(content, list):
        texts = [
            item["text"]
            for item in content
            if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str)
        ]
        for text in texts:
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                return parsed
            return {"value": parsed}
        if texts:
            return {"text": "\n".join(texts)}

    return result


class CodemodeClient:
    """Async client for Codemode's loopback `/health`, `/orchestrate`, and `/mcp` endpoints."""

    def __init__(
        self,
        base_url: str | None = None,
        auth_token: str | None = None,
        allow_remote: bool | None = None,
    ) -> None:
        resolved_allow_remote = (
            bool(allow_remote) if allow_remote is not None else _env_flag_enabled("MAGNITUDE_ALLOW_REMOTE")
        )
        raw_url = (
            base_url
            if base_url is not None
            else (os.environ.get("MAGNITUDE_CODEMODE_URL") or DEFAULT_CODEMODE_URL)
        )
        self.allow_remote = resolved_allow_remote
        self.base_url = validate_loopback_url(raw_url, allow_remote=resolved_allow_remote)
        raw_token = auth_token if auth_token is not None else os.environ.get("MAGNITUDE_CODEMODE_TOKEN")
        stripped_token = raw_token.strip() if isinstance(raw_token, str) else ""
        self.auth_token: str | None = stripped_token or None
        self._rpc_ids = itertools.count(1)

    def _headers(self) -> dict[str, str]:
        token = self.auth_token.strip() if isinstance(self.auth_token, str) else ""
        if token:
            return {"Authorization": f"Bearer {token}"}
        return {}

    def _make_http_client(
        self,
        timeout: float,
        extra_headers: dict[str, str] | None = None,
    ) -> httpx.AsyncClient:
        headers = {**self._headers(), **(extra_headers or {})}
        return httpx.AsyncClient(
            timeout=timeout,
            headers=headers,
            follow_redirects=False,
            trust_env=False,
        )

    async def _send_request(
        self,
        method: str,
        path: str,
        *,
        timeout: float,
        json_body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        url = f"{self.base_url}{path}"
        try:
            async with self._make_http_client(timeout=timeout, extra_headers=extra_headers) as client:
                response = await client.request(method, url, json=json_body)
        except httpx.TimeoutException as exc:
            raise CodemodeError("codemode_timeout", f"Codemode request timed out for {path}: {exc}") from exc
        except httpx.HTTPError as exc:
            raise CodemodeError("codemode_unreachable", f"Codemode transport error for {path}: {exc}") from exc

        if not (200 <= response.status_code < 300):
            snippet = response.text[:200].strip()
            detail = f"Codemode HTTP {response.status_code} for {path}"
            if snippet:
                detail = f"{detail}: {snippet}"
            raise CodemodeError("codemode_http_error", detail)
        return response

    @staticmethod
    def _parse_json_dict(response: httpx.Response, path: str) -> dict[str, Any]:
        try:
            data = response.json()
        except ValueError as exc:
            raise CodemodeError("invalid_response", f"Invalid JSON from Codemode {path}: {exc}") from exc
        if not isinstance(data, dict):
            raise CodemodeError("invalid_response", f"Expected JSON object from Codemode {path}.")
        return data

    async def health(self, timeout: float = 2.0) -> dict[str, Any]:
        """Query Codemode daemon health (`GET /health`)."""
        response = await self._send_request("GET", "/health", timeout=timeout)
        return self._parse_json_dict(response, "/health")

    async def orchestrate(self, payload: dict[str, Any], *, timeout: float = 2.2) -> dict[str, Any]:
        """Send an orchestration turn payload (`POST /orchestrate`)."""
        response = await self._send_request("POST", "/orchestrate", timeout=timeout, json_body=payload)
        return self._parse_json_dict(response, "/orchestrate")

    async def call_mcp_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        timeout: float = 15.0,
    ) -> dict[str, Any]:
        """Invoke a Codemode MCP tool via JSON-RPC 2.0 `tools/call` (`POST /mcp`)."""
        request_id = next(self._rpc_ids)
        rpc_payload = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {
                "name": name,
                "arguments": arguments,
            },
        }
        response = await self._send_request(
            "POST",
            "/mcp",
            timeout=timeout,
            json_body=rpc_payload,
            extra_headers={
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
            },
        )
        content_type = response.headers.get("content-type", "").lower()
        if "text/event-stream" in content_type:
            rpc_msg = _parse_sse_jsonrpc(response.text, request_id)
        else:
            rpc_msg = self._parse_json_dict(response, "/mcp")
        return _unwrap_mcp_result(rpc_msg)
