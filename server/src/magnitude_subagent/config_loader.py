"""Safe discovery of Antigravity skills_paths and allowlisted MCP servers."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from google.antigravity import types


SELF_MCP_SERVER_NAMES = frozenset({
    "magnitude-subagent",
    "magnitude_subagent",
    "maglocal",
    "magnitude-subagent_maglocal",
})


def _default_skill_roots() -> list[Path]:
    home = Path.home()
    return [
        home / ".gemini" / "config" / "skills",
        home / ".agents" / "skills",
    ]


def resolve_skills_paths(
    skills: list[str] | None,
    workspace: str | None,
    global_skill_roots: list[Path] | None = None,
) -> list[str]:
    """Resolve skills_paths for a Magnitude subagent.

    - skills=None: auto-loads only <workspace>/.agents/skills if it exists.
    - skills=[]: disables all skills.
    - skills=[...]: resolves each entry as an explicit directory path or a skill name
      under workspace/.agents/skills or global skill roots.
    """
    ws_skills_dir = (Path(workspace) / ".agents" / "skills") if workspace else None

    if skills is None:
        if ws_skills_dir and ws_skills_dir.is_dir():
            return [str(ws_skills_dir)]
        return []

    if not skills:
        return []

    roots: list[Path] = []
    if ws_skills_dir and ws_skills_dir.is_dir():
        roots.append(ws_skills_dir)
    roots.extend(global_skill_roots if global_skill_roots is not None else _default_skill_roots())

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


def _load_mcp_json(path: Path, plugin_root: str | None = None) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    servers = raw.get("mcpServers", {}) if isinstance(raw, dict) else {}
    return {
        k: _expand_plugin_root(v, plugin_root)
        for k, v in servers.items()
        if isinstance(k, str) and isinstance(v, dict)
    }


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
        headers = spec.get("headers") if isinstance(spec.get("headers"), dict) else None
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
        cmd = str(spec.get("command") or "").lower()
        args = " ".join(str(a).lower() for a in (spec.get("args") or []) if isinstance(a, (str, int, float)))
        if "magnitude-subagent" in cmd or "magnitude-subagent" in args or "magnitude_subagent" in args:
            return True
    return False


def load_allowlisted_mcp_servers(
    names: list[str] | None,
    global_mcp_config: Path | None = None,
    plugins_dir: Path | None = None,
    config_json: Path | None = None,
) -> list[types.McpStdioServer | types.McpStreamableHttpServer]:
    """Load only explicitly allowlisted MCP servers, always stripping self."""
    if not names:
        return []

    gemini_cfg_dir = Path.home() / ".gemini" / "config"
    mcp_path = global_mcp_config if global_mcp_config is not None else gemini_cfg_dir / "mcp_config.json"
    p_dir = plugins_dir if plugins_dir is not None else gemini_cfg_dir / "plugins"
    cfg_json = config_json if config_json is not None else gemini_cfg_dir / "config.json"

    catalog: dict[str, dict[str, Any]] = {}
    disabled = _disabled_plugin_names(cfg_json)
    if p_dir.is_dir():
        for plugin_sub in sorted(p_dir.iterdir()):
            if not plugin_sub.is_dir() or plugin_sub.name in disabled:
                continue
            catalog.update(_load_mcp_json(plugin_sub / "mcp_config.json", plugin_root=str(plugin_sub)))
    catalog.update(_load_mcp_json(mcp_path))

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
