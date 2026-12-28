"""Magnitude HTTP + CLI client for model discovery and loading."""

from __future__ import annotations

import asyncio
import json
import os
import time
from copy import deepcopy
from typing import Any
from urllib.parse import urlparse
from urllib.request import getproxies, proxy_bypass

import httpx

from magnitude_subagent.model_catalog import MagnitudeModelInfo, cli_profile, merge_catalog
from magnitude_subagent.structured_output import SUMMARY_SCHEMA, InvalidStructuredOutput, strict_json_loads


DEFAULT_BASE_URL = "http://127.0.0.1:10100/inference/v1"
QWEN35_4B_GGUF = "hf:unsloth/Qwen3.5-4B-MTP-GGUF/Qwen3.5-4B-UD-Q4_K_XL.gguf"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _is_default_loopback_endpoint(url: str) -> bool:
    parsed = urlparse(url)
    default = urlparse(DEFAULT_BASE_URL)
    return (
        parsed.scheme == default.scheme
        and (parsed.hostname or "").lower() in _LOOPBACK_HOSTS
        and parsed.port == default.port
        and parsed.path == default.path
        and not parsed.params
        and not parsed.query
        and not parsed.fragment
        and parsed.username is None
        and parsed.password is None
    )


def _validate_base_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise MagnitudeError("invalid_base_url", f"Invalid Magnitude base URL: '{url}'.")
    allow_remote = os.environ.get("MAGNITUDE_ALLOW_REMOTE", "").strip().lower() in (
        "1",
        "true",
        "yes",
    )
    host = parsed.hostname.lower()
    if not allow_remote and host not in _LOOPBACK_HOSTS:
        raise MagnitudeError(
            "remote_host_blocked",
            f"Refusing non-loopback Magnitude URL '{url}'. "
            "Set MAGNITUDE_ALLOW_REMOTE=1 to allow remote inference hosts.",
        )
    return url.rstrip("/")


class MagnitudeError(Exception):
    """Typed error returned by Magnitude client operations."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


def _extract_residency_status(entry: dict[str, Any]) -> str:
    """Extract residency status ('Ready', 'Unloaded', 'Stopped', etc.) from Magnitude CLI JSON."""
    acq = entry.get("acquisitionState")
    if isinstance(acq, dict):
        res = acq.get("residencyState")
        if isinstance(res, dict) and isinstance(res.get("_tag"), str):
            return res["_tag"]
        if acq.get("_tag") == "Unavailable":
            return "Unavailable"
    if isinstance(entry.get("status"), str):
        return entry["status"]
    return "Unknown"


def _normalize_cli_model(entry: dict[str, Any]) -> MagnitudeModelInfo:
    model_id = str(entry.get("modelId") or entry.get("id") or "")
    pres = entry.get("presentation")
    display_name = pres.get("displayName") if isinstance(pres, dict) else None
    name = str(display_name or entry.get("name") or model_id)
    return {
        "id": model_id,
        "name": name,
        "status": _extract_residency_status(entry),
        "profile": {"cli": cli_profile(entry)},
    }


class MagnitudeClient:
    """Async client talking to Magnitude's OpenAI-compatible HTTP endpoint and CLI."""

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout: float | None = None,
        cli_cache_ttl: float = 10.0,
    ) -> None:
        raw_url = base_url or os.environ.get("MAGNITUDE_BASE_URL") or DEFAULT_BASE_URL
        self.base_url = _validate_base_url(raw_url)
        self.api_key = api_key if api_key is not None else os.environ.get("MAGNITUDE_API_KEY")
        self.timeout = 10.0 if timeout is None else timeout
        self.structured_timeout = 30.0 if timeout is None else timeout
        self.cli_cache_ttl = max(0.0, float(cli_cache_ttl))
        self._cli_cache: tuple[float, list[MagnitudeModelInfo]] | None = None

    @property
    def uses_local_cli(self) -> bool:
        return urlparse(self.base_url).hostname in _LOOPBACK_HOSTS

    def _invalidate_cli_cache(self) -> None:
        self._cli_cache = None

    def _headers(self) -> dict[str, str]:
        if self.api_key:
            return {"Authorization": f"Bearer {self.api_key}"}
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

    def validate_text_endpoint(self) -> str:
        """Fail closed before sending credentials or prompts to a proxied endpoint."""
        try:
            base_url = _validate_base_url(self.base_url)
            endpoint = httpx.URL(base_url)
            parsed = urlparse(base_url)
            if (
                parsed.username is not None or parsed.password is not None or "?" in base_url or "#" in base_url
                or endpoint.scheme != parsed.scheme or endpoint.host.lower() != parsed.hostname
                or endpoint.port != (parsed.port if parsed.port != {"http": 80, "https": 443}[parsed.scheme] else None)
            ):
                raise ValueError()
        except (ValueError, MagnitudeError, httpx.InvalidURL):
            raise MagnitudeError("invalid_structured_base_url", "Invalid structured chat endpoint.") from None
        proxies = getproxies()
        if (proxies.get(endpoint.scheme) or proxies.get("all")) and not (
            endpoint.host and proxy_bypass(endpoint.host)
        ):
            raise MagnitudeError("structured_proxy_blocked", "Structured chat is unavailable with an applicable proxy configured.")
        return base_url

    def supports_summary_constraint(self, model: str) -> bool:
        return _is_default_loopback_endpoint(self.base_url) and model == QWEN35_4B_GGUF

    async def complete_text(
        self,
        model: str,
        prompt: str,
        instruction: str,
        *,
        constrain_summary: bool = False,
        temperature: float | None = None,
        top_p: float | None = None,
    ) -> str:
        """One bounded text-only completion; no SDK, tool definitions, or dispatch."""
        base_url = self.validate_text_endpoint()
        request: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": instruction},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
        }
        if _is_default_loopback_endpoint(base_url) and model == QWEN35_4B_GGUF:
            request.update(reasoning_effort="none", max_tokens=768, temperature=0)
        if temperature is not None:
            request["temperature"] = temperature
        if top_p is not None:
            request["top_p"] = top_p
        if constrain_summary:
            if not self.supports_summary_constraint(model):
                raise MagnitudeError("unsupported_summary_constraint", "Provider schema was verified only on local Magnitude with the pinned Qwen GGUF.")
            request["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "magnitude_summary", "strict": True, "schema": SUMMARY_SCHEMA},
            }
        body = bytearray()
        async with asyncio.timeout(self.structured_timeout), self._make_http_client(
            self.structured_timeout,
            {"Accept-Encoding": "identity"},
        ) as client:
            async with client.stream("POST", f"{base_url}/chat/completions", json=request) as response:
                response.raise_for_status()
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    raise InvalidStructuredOutput()
                async for chunk in response.aiter_bytes(chunk_size=8192):
                    if len(body) + len(chunk) > 64 * 1024:
                        raise InvalidStructuredOutput()
                    body.extend(chunk)

        try:
            payload = strict_json_loads(body)
            if not isinstance(payload["choices"], list):
                raise InvalidStructuredOutput()
            choice, = payload["choices"]
            message = choice["message"]
            if (
                choice["finish_reason"] != "stop" or message["role"] != "assistant"
                or message.get("tool_calls") not in (None, []) or message.get("function_call") is not None
                or message.get("refusal") or not isinstance(message["content"], str)
            ):
                raise InvalidStructuredOutput()
            return message["content"]
        except (ValueError, KeyError, TypeError, RecursionError):
            raise InvalidStructuredOutput() from None

    async def _get_http_catalog(self) -> dict[str, dict[str, Any]]:
        """Query the native HTTP model catalog, preserving exact model IDs."""
        payload: Any = None
        for attempt in range(2):
            try:
                async with self._make_http_client(self.timeout) as client:
                    resp = await client.get(f"{self.base_url}/models")
                    resp.raise_for_status()
                    payload = resp.json()
                break
            except (httpx.ConnectError, httpx.HTTPStatusError) as exc:
                is_retryable = isinstance(exc, httpx.ConnectError) or exc.response.status_code == 503
                if attempt == 0 and is_retryable:
                    await asyncio.sleep(0.25)
                    continue
                raise MagnitudeError(
                    "magnitude_unreachable",
                    f"Cannot reach Magnitude at {self.base_url}: {exc}",
                ) from exc
            except httpx.HTTPError as exc:
                raise MagnitudeError(
                    "magnitude_unreachable",
                    f"Cannot reach Magnitude at {self.base_url}: {exc}",
                ) from exc
            except ValueError as exc:
                raise MagnitudeError(
                    "magnitude_invalid_response",
                    f"Invalid JSON from Magnitude /models: {exc}",
                ) from exc

        data = payload.get("data", []) if isinstance(payload, dict) else []
        if not isinstance(data, list):
            raise MagnitudeError("magnitude_invalid_response", "Magnitude /models data must be a list.")
        return {item["id"]: item for item in data if isinstance(item, dict)
                and isinstance(item.get("id"), str) and item["id"]}

    async def _get_http_models(self) -> list[str]:
        """Return the IDs reported by the HTTP endpoint, not residency."""
        return list(await self._get_http_catalog())

    async def _list_cli_models(self) -> list[MagnitudeModelInfo] | None:
        """Query `magnitude models list --json` and normalize to compact MagnitudeModelInfo."""
        if self.cli_cache_ttl > 0 and self._cli_cache is not None:
            cached_at, cached_models = self._cli_cache
            if (time.monotonic() - cached_at) < self.cli_cache_ttl:
                return deepcopy(cached_models)
        try:
            proc = await asyncio.create_subprocess_exec(
                "magnitude",
                "models",
                "list",
                "--json",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError:
            return None
        try:
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=self.timeout)
        except (TimeoutError, asyncio.CancelledError) as exc:
            await self._stop_cli_process(proc)
            if isinstance(exc, asyncio.CancelledError):
                raise
            return None

        if proc.returncode != 0:
            return None

        try:
            parsed: Any = json.loads(stdout.decode("utf-8", errors="replace"))
        except ValueError:
            return None

        raw_list: list[Any] | None = None
        if isinstance(parsed, dict) and isinstance(parsed.get("models"), list):
            raw_list = parsed["models"]
        elif isinstance(parsed, list):
            raw_list = parsed
        if raw_list is None:
            return None

        models = [
            _normalize_cli_model(item)
            for item in raw_list
            if isinstance(item, dict) and (item.get("modelId") or item.get("id"))
        ]
        if self.cli_cache_ttl > 0:
            self._cli_cache = (time.monotonic(), models)
        return deepcopy(models)

    @staticmethod
    async def _stop_cli_process(proc: asyncio.subprocess.Process) -> None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        await proc.communicate()

    async def get_active_models(self) -> list[str]:
        """Verify reachability and return only models confirmed Ready by the CLI."""
        http_ids = set(await self._get_http_models())
        cli_models = await self._list_cli_models() if self.uses_local_cli else None
        return [model["id"] for model in cli_models or []
                if model.get("status") == "Ready" and model.get("id") in http_ids]

    async def get_status(self) -> dict[str, Any]:
        """Return Magnitude reachability, Ready models, and compact installed catalog."""
        http_models = await self._get_http_catalog()
        cli_models = await self._list_cli_models() if self.uses_local_cli else None
        active = [m["id"] for m in cli_models or []
                  if m.get("status") == "Ready" and m.get("id") in http_models]

        result: dict[str, Any] = {
            "status": "ok",
            "base_url": self.base_url,
            "active_models": active,
            "model_readiness": "verified" if cli_models is not None else "unknown",
            "default_model": active[0] if active else None,
        }
        result["installed_models"] = merge_catalog(cli_models, http_models)
        return result

    async def load_model(self, model_id: str, timeout: float = 120.0) -> dict[str, Any]:
        """Load a model in Magnitude via `magnitude models load <model_id>` and verify Ready."""
        if not self.uses_local_cli:
            raise MagnitudeError("remote_model_load_unsupported", "Load models on the remote Magnitude host.")
        try:
            proc = await asyncio.create_subprocess_exec(
                "magnitude",
                "models",
                "load",
                model_id,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            raise MagnitudeError("magnitude_cli_unavailable", str(exc)) from exc

        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError as exc:
            await self._stop_cli_process(proc)
            raise MagnitudeError(
                "model_load_timeout",
                f"Timed out after {timeout}s loading model '{model_id}'.",
            ) from exc

        except asyncio.CancelledError:
            await self._stop_cli_process(proc)
            raise

        if proc.returncode != 0:
            detail = (stderr or stdout).decode("utf-8", errors="replace").strip()
            raise MagnitudeError(
                "model_load_failed",
                f"magnitude models load '{model_id}' exited {proc.returncode}: {detail}",
            )

        self._invalidate_cli_cache()
        active = await self.get_active_models()
        if model_id not in active:
            raise MagnitudeError(
                "model_load_failed",
                f"magnitude models load '{model_id}' exited 0 but model is not Ready (active: {active}).",
            )
        return {
            "status": "loaded",
            "model_id": model_id,
            "active_models": active,
        }

    async def resolve_model(self, requested_model: str | None, auto_load: bool) -> str:
        """Resolve model to use without silent switching unless `auto_load=True`."""
        if not self.uses_local_cli:
            if requested_model is None:
                raise MagnitudeError("model_required", "Specify the model ID for a remote Magnitude host.")
            if requested_model not in await self._get_http_models():
                raise MagnitudeError("model_not_available", "The remote Magnitude catalog does not list the model.")
            return requested_model
        active = await self.get_active_models()
        if requested_model is None:
            if not active:
                raise MagnitudeError(
                    "no_active_model",
                    "No model is confirmed Ready. Check the Magnitude CLI and call magnitude_load_model if needed.",
                )
            return active[0]

        if requested_model in active:
            return requested_model

        if auto_load:
            await self.load_model(requested_model)
            return requested_model

        raise MagnitudeError(
            "model_not_loaded",
            f"Requested model '{requested_model}' is not currently loaded (active: {active}). "
            "Pass auto_load=True or call magnitude_load_model first.",
        )
