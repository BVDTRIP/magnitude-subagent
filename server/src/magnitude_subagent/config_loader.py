"""Safe discovery of multi-harness skills_paths and allowlisted MCP servers."""

from __future__ import annotations

import json
import os
import sys
import tomllib
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from google.antigravity import types

from magnitude_subagent.harness_profiles import get_active_harness_profile


SELF_MCP_SERVER_NAMES = frozenset({
    "magnitude-subagent",
    "magnitude_subagent",
    "maglocal",
    "magnitude-subagent_maglocal",
})


def _workspace_skill_roots(workspace: str | None) -> list[Path]:
    if not workspace:
        return []
    ws = Path(workspace)
    candidates = (
        ws / ".agents" / "skills",
        ws / ".claude" / "skills",
        ws / ".cursor" / "skills",
        ws / ".codex" / "skills",
    )
    roots: list[Path] = []
    seen: set[Path] = set()
    for candidate in candidates:
        if candidate.is_dir() and candidate not in seen:
            seen.add(candidate)
            roots.append(candidate)
    return roots


def resolve_skills_paths(
    skills: list[str] | None,
    workspace: str | None,
    global_skill_roots: list[Path] | None = None,
) -> list[str]:
    """Resolve skills_paths for a Magnitude subagent.

    - skills=None: auto-loads existing workspace skill directories (.agents, .claude,
      .cursor, .codex) in priority order, deduplicated.
    - skills=[]: disables all skills.
    - skills=[...]: resolves each entry as an explicit directory path or a skill name
      under workspace skill directories or active harness global skill roots.
    """
    ws_roots = _workspace_skill_roots(workspace)

    if skills is None:
        return [str(p) for p in ws_roots]

    if not skills:
        return []

    global_roots = (
        global_skill_roots
        if global_skill_roots is not None
        else list(get_active_harness_profile().skill_roots)
    )
    roots: list[Path] = []
    seen_roots: set[Path] = set()
    for root in [*ws_roots, *global_roots]:
        if root not in seen_roots:
            seen_roots.add(root)
            roots.append(root)

    resolved: list[str] = []
    seen: set[str] = set()
    for entry in skills:
        candidate_path = Path(entry).expanduser()
        is_explicit_path = candidate_path.is_absolute() or ("/" in entry) or ("\\" in entry)
        if candidate_path.is_dir() and (is_explicit_path or (candidate_path / "SKILL.md").is_file()):
            norm = str(candidate_path.resolve())
            if norm not in seen:
                seen.add(norm)
                resolved.append(norm)
            continue

        found: Path | None = None
        for root in roots:
            skill_dir = root / entry
            if skill_dir.is_dir() and (skill_dir / "SKILL.md").is_file():
                found = skill_dir
                break

        if found is None:
            raise ValueError(
                f"Unknown skill '{entry}'. Searched roots: {[str(r) for r in roots]}"
            )

        norm = str(found)
        if norm not in seen:
            seen.add(norm)
            resolved.append(norm)

    return resolved


def _expand_plugin_root(value: Any, plugin_root: str | None) -> Any:
    if plugin_root is None:
        return value
    if isinstance(value, str):
        return value.replace("${PLUGIN_ROOT}", plugin_root)
    if isinstance(value, list):
        return [_expand_plugin_root(item, plugin_root) for item in value]
    if isinstance(value, dict):
        return {k: _expand_plugin_root(v, plugin_root) for k, v in value.items()}
    return value


def _normalize_mcp_spec(spec: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(spec)
    command = normalized.get("command")
    if isinstance(command, list):
        if command:
            extra_args = [str(a) for a in command[1:]]
            existing_args = normalized.get("args") if isinstance(normalized.get("args"), list) else []
            normalized["command"] = str(command[0])
            normalized["args"] = extra_args + [str(a) for a in existing_args]
        else:
            normalized.pop("command", None)
    if not isinstance(normalized.get("env"), dict) and isinstance(normalized.get("environment"), dict):
        normalized["env"] = normalized["environment"]
    if not isinstance(normalized.get("headers"), dict) and isinstance(normalized.get("http_headers"), dict):
        normalized["headers"] = normalized["http_headers"]
    return normalized


def _load_mcp_json(path: Path, plugin_root: str | None = None) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}

    result: dict[str, dict[str, Any]] = {}
    for key in ("mcpServers", "mcp"):
        servers = raw.get(key)
        if not isinstance(servers, dict):
            continue
        for k, v in servers.items():
            if not isinstance(k, str) or not isinstance(v, dict):
                continue
            if v.get("enabled") is False or v.get("disabled") is True:
                continue
            result[k] = _normalize_mcp_spec(_expand_plugin_root(v, plugin_root))
    return result


def _load_mcp_toml(path: Path) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}
    servers = raw.get("mcp_servers", {}) if isinstance(raw, dict) else {}
    if not isinstance(servers, dict):
        return {}

    result: dict[str, dict[str, Any]] = {}
    for k, v in servers.items():
        if not isinstance(k, str) or not isinstance(v, dict):
            continue
        if v.get("enabled") is False:
            continue
        result[k] = _normalize_mcp_spec(v)
    return result


def _load_mcp_file(path: Path, plugin_root: str | None = None) -> dict[str, dict[str, Any]]:
    if path.suffix.lower() == ".toml":
        return _load_mcp_toml(path)
    return _load_mcp_json(path, plugin_root=plugin_root)


def _disabled_plugin_names(config_json: Path) -> set[str]:
    if not config_json.is_file():
        return set()
    try:
        raw = json.loads(config_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    plugins_map = raw.get("plugins", {}) if isinstance(raw, dict) else {}
    if not isinstance(plugins_map, dict):
        return set()
    return {
        name
        for name, entry in plugins_map.items()
        if isinstance(entry, dict) and entry.get("enabled") is False
    }


def _to_sdk_mcp_server(
    name: str, spec: dict[str, Any]
) -> types.McpStdioServer | types.McpStreamableHttpServer:
    url = spec.get("url") or spec.get("serverUrl")
    if isinstance(url, str) and url:
        headers = dict(spec.get("headers")) if isinstance(spec.get("headers"), dict) else {}
        if spec.get("bearer_token_env_var") or spec.get("env_http_headers"):
            parsed = urlsplit(url)
            if parsed.scheme.lower() != "https" or not parsed.hostname or parsed.username is not None or parsed.password is not None:
                raise ValueError(f"MCP server '{name}' environment-backed headers require HTTPS.")
            header_names = {header.lower() for header in headers}
            bearer_env = spec.get("bearer_token_env_var")
            if bearer_env and "authorization" not in header_names:
                if not isinstance(bearer_env, str):
                    raise ValueError(f"MCP server '{name}' has an invalid bearer_token_env_var.")
                token = os.environ.get(bearer_env)
                if not token:
                    raise ValueError(f"MCP server '{name}' requires environment variable '{bearer_env}'.")
                headers["Authorization"] = f"Bearer {token}"
                header_names.add("authorization")
            env_headers = spec.get("env_http_headers")
            if env_headers:
                if not isinstance(env_headers, dict):
                    raise ValueError(f"MCP server '{name}' has invalid env_http_headers.")
                for header, env_name in env_headers.items():
                    if not isinstance(header, str) or not isinstance(env_name, str):
                        raise ValueError(f"MCP server '{name}' has invalid env_http_headers.")
                    if header.lower() in header_names:
                        continue
                    value = os.environ.get(env_name)
                    if not value:
                        raise ValueError(f"MCP server '{name}' requires environment variable '{env_name}'.")
                    headers[header] = value
                    header_names.add(header.lower())
        kwargs: dict[str, Any] = {"name": name, "url": url}
        if headers:
            kwargs["headers"] = headers
        return types.McpStreamableHttpServer(**kwargs)

    command = spec.get("command")
    if isinstance(command, str) and command:
        args = spec.get("args") if isinstance(spec.get("args"), list) else []
        env = spec.get("env") if isinstance(spec.get("env"), dict) else None
        kwargs = {"name": name, "command": command, "args": [str(a) for a in args]}
        if env:
            kwargs["env"] = {str(k): str(v) for k, v in env.items()}
        return types.McpStdioServer(**kwargs)

    raise ValueError(f"MCP server '{name}' has neither 'command' nor 'url'.")


def _is_self_mcp_server(name: str, spec: dict[str, Any] | None = None) -> bool:
    if name.strip().lower() in SELF_MCP_SERVER_NAMES:
        return True
    if isinstance(spec, dict):
        args = spec.get("args")
        values = [spec.get("command"), *(args if isinstance(args, list) else [])]
        for value in values:
            if not isinstance(value, str):
                continue
            token = value.lower().replace("\\", "/")
            path = Path(token)
            # Direct launchers and Python modules identify the server. An ordinary
            # script's enclosing checkout, on its own, does not identify it.
            if path.stem in {"magnitude-subagent", "magnitude_subagent"}:
                return True
            if token.startswith("magnitude_subagent.") or ("/" + token).endswith("/magnitude_subagent/main.py"):
                return True
            if ("/" not in token or any(marker in token for marker in (";", "'", '"', " && "))) and (
                "magnitude-subagent" in token or "magnitude_subagent" in token
            ):
                return True
    return False


def load_allowlisted_mcp_servers(
    names: list[str] | None,
    global_mcp_config: Path | None = None,
    plugins_dir: Path | None = None,
    config_json: Path | None = None,
    mcp_config_paths: list[Path] | None = None,
) -> list[types.McpStdioServer | types.McpStreamableHttpServer]:
    """Load only explicitly allowlisted MCP servers, always stripping self."""
    if not names:
        return []

    if global_mcp_config is None and mcp_config_paths is None:
        profile = get_active_harness_profile()
        config_paths = list(profile.mcp_config_paths)
        p_dir = plugins_dir if plugins_dir is not None else profile.plugins_dir
        cfg_json = config_json if config_json is not None else profile.config_json
    elif mcp_config_paths is not None:
        config_paths = list(mcp_config_paths)
        if global_mcp_config is not None and global_mcp_config not in config_paths:
            config_paths.append(global_mcp_config)
        p_dir = plugins_dir
        cfg_json = config_json
    else:
        gemini_cfg_dir = Path.home() / ".gemini" / "config"
        config_paths = [global_mcp_config] if global_mcp_config is not None else []
        p_dir = plugins_dir if plugins_dir is not None else gemini_cfg_dir / "plugins"
        cfg_json = config_json if config_json is not None else gemini_cfg_dir / "config.json"

    catalog: dict[str, dict[str, Any]] = {}
    disabled = _disabled_plugin_names(cfg_json) if cfg_json is not None else set()
    if p_dir is not None and p_dir.is_dir():
        for plugin_sub in sorted(p_dir.iterdir()):
            if not plugin_sub.is_dir() or plugin_sub.name in disabled:
                continue
            catalog.update(
                _load_mcp_file(plugin_sub / "mcp_config.json", plugin_root=str(plugin_sub))
            )
    for cfg_path in reversed(config_paths):
        catalog.update(_load_mcp_file(cfg_path))

    result: list[types.McpStdioServer | types.McpStreamableHttpServer] = []
    seen: set[str] = set()
    for name in names:
        spec = catalog.get(name)
        if _is_self_mcp_server(name, spec):
            print(
                f"[magnitude-subagent] Stripped '{name}' from child mcp_servers to prevent recursion.",
                file=sys.stderr,
            )
            continue
        if name in seen:
            continue
        if spec is None:
            raise ValueError(
                f"Unknown MCP server '{name}'. Available: {sorted(k for k, v in catalog.items() if not _is_self_mcp_server(k, v))}"
            )
        seen.add(name)
        result.append(_to_sdk_mcp_server(name, spec))

    return result
