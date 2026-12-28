"""Read-only inventory of shipped integration capabilities, not live model health."""
from __future__ import annotations

import hashlib
from importlib.metadata import PackageNotFoundError, version
import os
from typing import Any

from magnitude_subagent import rtk_filter, pal_adapter, deepagents_adapter, mcp_agent_workflows, microsandbox_adapter
from magnitude_subagent.codemode_client import CodemodeError, validate_loopback_url
from magnitude_subagent.magnitude_client import MagnitudeError


def _installed(name: str) -> str | None:
    try:
        return version(name)
    except PackageNotFoundError:
        return None


def integration_inventory() -> list[dict[str, Any]]:
    def package(ident, name, pin, packages, scope, limit):
        observed = {pkg: _installed(pkg) for pkg in packages}
        matches = all(observed[pkg] == expected for pkg, expected in packages.items())
        return {
            "id": ident, "name": name, "version": pin,
            "state": "present" if matches else "unavailable",
            "installed_versions": observed,
            "scope": scope, "limit": limit,
        }

    def probe(ident, name, pin, scope, limit):
        return {
            "id": ident, "name": name, "version": pin,
            "state": "offline_only", "installed_versions": {},
            "scope": scope, "limit": limit,
        }

    def managed(ident, name, pin, runtime, scope, limit):
        try:
            runtime()
            state = "present"
        except (MagnitudeError, OSError):
            state = "unavailable"
        return {
            "id": ident, "name": name, "version": pin, "state": state,
            "installed_versions": {}, "scope": scope, "limit": limit,
        }

    result = [
        package("json-repair", "JSON Repair", "0.64.10", {"json-repair": "0.64.10"},
                "Opt-in final JSON summary repair.", "No automatic SDK tool-call repair."),
        package("ast-grep", "AST-Grep", "0.51.3", {"ast-grep-py": "0.51.3"},
                "Opt-in agent tool for inline Python search and preview.", "No filesystem edits or automatic apply."),
        package("guidance", "Guidance", "0.3.1", {"guidance": "0.3.1", "llguidance": "1.5.0"},
                "Offline JSON grammar validation.", "Not constrained decoding."),
        package("pydantic-ai", "Pydantic AI", "2.81.0", {"pydantic-ai-slim": "2.81.0"},
                "Optional typed documentation outline.", "Model compatibility has not been verified live."),
    ]
    state = "unavailable"
    if rtk_filter.supported_platform():
        binary, _ = rtk_filter._binary()
        try:
            if not binary.is_symlink() and binary.is_file() and binary.stat().st_size <= 64 * 1024 * 1024:
                with binary.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                if digest == rtk_filter.EXPECTED_SHA256:
                    state = "present"
        except OSError:
            pass
    result.insert(2, {
        "id": "rtk", "name": "RTK OSS", "version": "1.3.0", "state": state,
        "installed_versions": {}, "scope": "Opt-in agent tool for inline git-status filtering on Windows x64.",
        "limit": "No automatic SDK output interception; other platforms unavailable.",
    })
    try:
        microsandbox_adapter.configured_runtime()
        microsandbox_state = "present"
    except (RuntimeError, OSError):
        microsandbox_state = "blocked"
    codemode_url = os.environ.get("MAGNITUDE_CODEMODE_URL", "").strip()
    if not codemode_url:
        codemode_state = "unavailable"
    else:
        allow_remote = os.environ.get("MAGNITUDE_ALLOW_REMOTE", "").strip().lower() in ("1", "true", "yes")
        try:
            validate_loopback_url(codemode_url, allow_remote=allow_remote)
            codemode_state = "present"
        except CodemodeError:
            codemode_state = "blocked"
    result.extend([
        probe("bfcl", "BFCL", "2026.3.23", "Versioned local tool-call fixture and offline scorer.",
              "Explicit local inference CLI for three single-turn fixtures. No full benchmark coverage."),
        managed("pal", "PAL MCP", "9.8.2", pal_adapter.configured_runtime,
                "Managed local single-turn chat; MAGNITUDE_PAL_ROOT.",
                "Configured path presence only; version and contract checked at invocation. No live model or codereview verification."),
        managed("deepagents", "Deep Agents", "0.7.47", deepagents_adapter.configured_runtime,
                "Managed virtual-files planning; MAGNITUDE_DEEPAGENTS_ROOT.",
                "Configured interpreter presence only. No durable restart, host files or live model verification."),
        managed("mcp-agent", "MCP Agent", "0.2.6", mcp_agent_workflows.configured_runtime,
                "Managed security/API/test review and synthesis; MAGNITUDE_MCP_AGENT_ROOT.",
                "Configured interpreter presence only. No live model, router or optimizer verification."),
        {
            "id": "microsandbox", "name": "Microsandbox", "version": "0.8.4",
            "state": microsandbox_state, "installed_versions": {},
            "scope": "Opt-in fixed two-guest isolation probe; MAGNITUDE_MICROSANDBOX_ROOT.",
            "limit": "Runtime presence is not live health or SDK shell isolation. Network enforcement is not verified. No host fallback.",
        },
        {
            "id": "codemode", "name": "Codemode Gateway", "version": "local",
            "state": codemode_state, "installed_versions": {},
            "scope": "Opt-in capability routing and MCP gateway; MAGNITUDE_CODEMODE_URL (defaults to http://127.0.0.1:4319).",
            "limit": "Config and loopback URL check only; not live health or daemon reachability.",
        },
        probe("capability-wiki", "Agent Capability Wiki", "local",
              "Local skill discovery catalog for smart routing.",
              "Routed via Codemode /orchestrate when enabled; no live health checked here."),
        probe("rizzo-flow", "Rizzo Flow (System One)", "local",
              "Optional zero-token intent router; MAGNITUDE_RIZZO_URL.",
              "Zero-token routing invoked by Codemode /orchestrate when enabled; fails open if offline."),
    ])
    return result
