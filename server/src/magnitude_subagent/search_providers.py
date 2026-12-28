"""Normalized search provider seam and loopback-safe SearXNG validation."""

from __future__ import annotations

import os
from typing import Any

from magnitude_subagent.codemode_client import validate_loopback_url

SEARCH_PROVIDER_IDS: tuple[str, ...] = (
    "auto",
    "exa",
    "you",
    "searxng",
    "duckduckgo",
    "wikipedia",
    "brave",
    "tavily",
)

_PROVIDER_SET = frozenset(SEARCH_PROVIDER_IDS)


def normalize_provider(provider_id: str | None) -> str:
    """Normalize a search provider identifier, falling back to `'auto'` when unknown."""
    if not isinstance(provider_id, str):
        return "auto"
    candidate = provider_id.strip().lower()
    return candidate if candidate in _PROVIDER_SET else "auto"


def validate_searxng_url(url: str, *, allow_remote: bool = False) -> str:
    """Validate a SearXNG endpoint URL using the shared loopback SSRF guard."""
    return validate_loopback_url(url, allow_remote=allow_remote)


def normalize_search_response(
    results: list[dict[str, Any]] | None,
    *,
    provider: str,
    error: str | None = None,
) -> dict[str, Any]:
    """Normalize upstream search hits into a uniform status/results envelope."""
    norm_provider = normalize_provider(provider)
    if isinstance(error, str) and error.strip():
        return {
            "status": "unavailable",
            "provider": norm_provider,
            "results": [],
            "error": error,
        }

    if not results:
        return {
            "status": "no_results",
            "provider": norm_provider,
            "results": [],
            "error": None,
        }

    normalized: list[dict[str, str]] = []
    for item in results:
        if not isinstance(item, dict):
            continue
        raw_title = item.get("title")
        raw_url = item.get("url")
        if not isinstance(raw_title, str) or not raw_title.strip():
            continue
        if not isinstance(raw_url, str) or not raw_url.strip():
            continue
        raw_snippet = item.get("snippet")
        snippet = raw_snippet.strip() if isinstance(raw_snippet, str) else ""
        raw_item_provider = item.get("provider")
        item_provider = (
            normalize_provider(raw_item_provider)
            if isinstance(raw_item_provider, str) and raw_item_provider.strip()
            else norm_provider
        )
        normalized.append(
            {
                "title": raw_title.strip(),
                "url": raw_url.strip(),
                "snippet": snippet,
                "provider": item_provider,
            }
        )

    if not normalized:
        return {
            "status": "no_results",
            "provider": norm_provider,
            "results": [],
            "error": None,
        }

    return {
        "status": "ok",
        "provider": norm_provider,
        "results": normalized,
        "error": None,
    }


def _env_present(name: str) -> bool:
    return bool(os.environ.get(name, "").strip())


def search_provider_catalog() -> list[dict[str, Any]]:
    """Return read-only metadata for supported search providers without exposing secret values."""
    return [
        {
            "id": "auto",
            "requires_key": False,
            "env_var": None,
            "configured": True,
        },
        {
            "id": "exa",
            "requires_key": False,
            "env_var": None,
            "configured": True,
        },
        {
            "id": "you",
            "requires_key": False,
            "env_var": None,
            "configured": True,
        },
        {
            "id": "searxng",
            "requires_key": False,
            "env_var": None,
            "configured": True,
        },
        {
            "id": "duckduckgo",
            "requires_key": False,
            "env_var": None,
            "configured": True,
        },
        {
            "id": "wikipedia",
            "requires_key": False,
            "env_var": None,
            "configured": True,
        },
        {
            "id": "brave",
            "requires_key": True,
            "env_var": "BRAVE_API_KEY",
            "configured": _env_present("BRAVE_API_KEY"),
        },
        {
            "id": "tavily",
            "requires_key": True,
            "env_var": "TAVILY_API_KEY",
            "configured": _env_present("TAVILY_API_KEY"),
        },
    ]
