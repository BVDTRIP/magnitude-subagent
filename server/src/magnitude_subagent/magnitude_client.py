"""Magnitude HTTP + CLI client for model discovery and loading."""

from __future__ import annotations

import asyncio
import json
import os
import time
from typing import Any, TypedDict
from urllib.parse import urlparse

import httpx


DEFAULT_BASE_URL = "http://127.0.0.1:10100/inference/v1"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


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


class MagnitudeModelInfo(TypedDict, total=False):
    id: str
    name: str
    status: str


def _extract_residency_status(entry: dict[str, Any]) -> str:
    """Extract residency status ('Ready', 'Unloaded', 'Stopped', etc.) from Magnitude CLI JSON."""
    acq = entry.get("acquisitionState")
    if isinstance(acq, dict):
        res = acq.get("residencyState")
        if isinstance(res, dict) and isinstance(res.get("_tag"), str):
            return res["_tag"]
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
    }


class MagnitudeClient:
    """Async client talking to Magnitude's OpenAI-compatible HTTP endpoint and CLI."""

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout: float = 10.0,
        cli_cache_ttl: float = 10.0,
    ) -> None:
        raw_url = base_url or os.environ.get("MAGNITUDE_BASE_URL") or DEFAULT_BASE_URL
        self.base_url = _validate_base_url(raw_url)
        self.api_key = api_key if api_key is not None else os.environ.get("MAGNITUDE_API_KEY")
        self.timeout = timeout
        self.cli_cache_ttl = max(0.0, float(cli_cache_ttl))
        self._cli_cache: tuple[float, list[MagnitudeModelInfo]] | None = None

    def _invalidate_cli_cache(self) -> None:
        self._cli_cache = None

    def _headers(self) -> dict[str, str]:
        if self.api_key:
            return {"Authorization": f"Bearer {self.api_key}"}
        return {}

    async def _get_http_models(self) -> list[str]:
        """Query Magnitude HTTP `/models` (confirms reachability and lists servable IDs)."""
        try:
            async with httpx.AsyncClient(timeout=self.timeout, headers=self._headers()) as client:
                resp = await client.get(f"{self.base_url}/models")
                resp.raise_for_status()
                payload = resp.json()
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
        return [str(item["id"]) for item in data if isinstance(item, dict) and "id" in item]

    async def _list_cli_models(self) -> list[MagnitudeModelInfo] | None:
        """Query `magnitude models list --json` and normalize to compact MagnitudeModelInfo."""
        if self.cli_cache_ttl > 0 and self._cli_cache is not None:
            cached_at, cached_models = self._cli_cache
            if (time.monotonic() - cached_at) < self.cli_cache_ttl:
                return [dict(m) for m in cached_models]
        try:
            proc = await asyncio.create_subprocess_exec(
                "magnitude",
                "models",
                "list",
                "--json",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=self.timeout)
        except (OSError, asyncio.TimeoutError):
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
        return [dict(m) for m in models]

    async def get_active_models(self) -> list[str]:
        """Return model IDs currently Ready (loaded in VRAM) in Magnitude.

        Verifies HTTP reachability via `/models` first, then filters to `Ready` models
        via `magnitude models list --json` when the CLI is available (falling back to
        `/models` only when the CLI is unavailable).
        """
        http_models = await self._get_http_models()
        cli_models = await self._list_cli_models()
        if cli_models is not None:
            ready = [m["id"] for m in cli_models if m.get("status") == "Ready" and m.get("id")]
            return ready
        return http_models

    async def get_status(self) -> dict[str, Any]:
        """Return Magnitude reachability, Ready models, and compact installed catalog."""
        http_models = await self._get_http_models()
        cli_models = await self._list_cli_models()
        if cli_models is not None:
            active = [m["id"] for m in cli_models if m.get("status") == "Ready" and m.get("id")]
        else:
            active = http_models

        result: dict[str, Any] = {
            "status": "ok",
            "base_url": self.base_url,
            "active_models": active,
            "default_model": active[0] if active else None,
        }
        if cli_models is not None:
            result["installed_models"] = cli_models
        return result

    async def load_model(self, model_id: str, timeout: float = 120.0) -> dict[str, Any]:
        """Load a model in Magnitude via `magnitude models load <model_id>` and verify Ready."""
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
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()
            raise MagnitudeError(
                "model_load_timeout",
                f"Timed out after {timeout}s loading model '{model_id}'.",
            ) from exc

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
        active = await self.get_active_models()
        if requested_model is None:
            if not active:
                raise MagnitudeError(
                    "no_active_model",
                    "Magnitude is running but has no loaded model. Call magnitude_load_model first.",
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
