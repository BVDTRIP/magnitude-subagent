"""Harness profile registry and environment resolution for multi-harness discovery."""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

SUPPORTED_HARNESSES = (
    "antigravity",
    "codex",
    "claude-code",
    "cursor",
    "opencode",
    "cline",
    "generic",
)

_AUTO_DISCOVERY_HARNESSES = (
    "codex",
    "claude-code",
    "cursor",
    "opencode",
    "cline",
)


@dataclass(frozen=True)
class HarnessProfile:
    """Filesystem paths for skills, MCP configs, and plugins for a given harness."""

    name: str
    skill_roots: tuple[Path, ...]
    mcp_config_paths: tuple[Path, ...]
    plugins_dir: Path | None
    config_json: Path | None


def _dedup_paths(paths: Iterable[Path]) -> tuple[Path, ...]:
    seen: set[Path] = set()
    result: list[Path] = []
    for path in paths:
        if path not in seen:
            seen.add(path)
            result.append(path)
    return tuple(result)


def _split_env_paths(raw: str | None) -> list[Path]:
    if not raw:
        return []
    paths: list[Path] = []
    for part in raw.split(os.pathsep):
        cleaned = part.strip()
        if cleaned:
            paths.append(Path(cleaned).expanduser())
    return paths


def get_harness_profile(harness: str, home: Path | None = None) -> HarnessProfile:
    """Return the HarnessProfile for a supported harness name."""
    normalized = harness.strip().lower()
    if normalized not in SUPPORTED_HARNESSES:
        raise ValueError(
            f"Unknown harness '{harness}'. Supported harnesses: {', '.join(SUPPORTED_HARNESSES)}"
        )

    base_home = home if home is not None else Path.home()
    agents_skills = base_home / ".agents" / "skills"

    if normalized == "antigravity":
        gemini_cfg = base_home / ".gemini" / "config"
        return HarnessProfile(
            name="antigravity",
            skill_roots=(gemini_cfg / "skills", agents_skills),
            mcp_config_paths=(gemini_cfg / "mcp_config.json",),
            plugins_dir=gemini_cfg / "plugins",
            config_json=gemini_cfg / "config.json",
        )
    if normalized == "codex":
        return HarnessProfile(
            name="codex",
            skill_roots=(base_home / ".codex" / "skills", agents_skills),
            mcp_config_paths=(base_home / ".codex" / "config.toml",),
            plugins_dir=None,
            config_json=None,
        )
    if normalized == "claude-code":
        return HarnessProfile(
            name="claude-code",
            skill_roots=(base_home / ".claude" / "skills", agents_skills),
            mcp_config_paths=(
                base_home / ".claude.json",
                base_home / ".claude" / "settings.json",
            ),
            plugins_dir=None,
            config_json=None,
        )
    if normalized == "cursor":
        return HarnessProfile(
            name="cursor",
            skill_roots=(base_home / ".cursor" / "skills", agents_skills),
            mcp_config_paths=(base_home / ".cursor" / "mcp.json",),
            plugins_dir=None,
            config_json=None,
        )
    if normalized == "opencode":
        opencode_cfg = base_home / ".config" / "opencode"
        return HarnessProfile(
            name="opencode",
            skill_roots=(opencode_cfg / "skills", agents_skills),
            mcp_config_paths=(opencode_cfg / "opencode.json",),
            plugins_dir=None,
            config_json=None,
        )
    if normalized == "cline":
        return HarnessProfile(
            name="cline",
            skill_roots=(base_home / ".cline" / "skills", agents_skills),
            mcp_config_paths=(base_home / ".cline" / "mcp_settings.json",),
            plugins_dir=None,
            config_json=None,
        )
    return HarnessProfile(
        name="generic",
        skill_roots=(agents_skills,),
        mcp_config_paths=(),
        plugins_dir=None,
        config_json=None,
    )


def get_active_harness_profile(
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> HarnessProfile:
    """Resolve the active HarnessProfile from environment variables and disk state."""
    source_env = os.environ if env is None else env
    raw_harness = (source_env.get("MAGNITUDE_HARNESS") or "").strip().lower() or "auto"

    if raw_harness == "auto":
        base = get_harness_profile("antigravity", home=home)
        skill_roots: list[Path] = list(base.skill_roots)
        mcp_config_paths: list[Path] = list(base.mcp_config_paths)
        for other_name in _AUTO_DISCOVERY_HARNESSES:
            other = get_harness_profile(other_name, home=home)
            for skill_root in other.skill_roots:
                if skill_root.exists():
                    skill_roots.append(skill_root)
            for mcp_path in other.mcp_config_paths:
                if mcp_path.exists():
                    mcp_config_paths.append(mcp_path)
        name = "auto"
        plugins_dir = base.plugins_dir
        config_json = base.config_json
    else:
        base = get_harness_profile(raw_harness, home=home)
        skill_roots = list(base.skill_roots)
        mcp_config_paths = list(base.mcp_config_paths)
        name = base.name
        plugins_dir = base.plugins_dir
        config_json = base.config_json

    override_skills = _split_env_paths(source_env.get("MAGNITUDE_SKILL_ROOTS"))
    override_mcp = _split_env_paths(source_env.get("MAGNITUDE_MCP_CONFIG_PATHS"))

    return HarnessProfile(
        name=name,
        skill_roots=_dedup_paths([*override_skills, *skill_roots]),
        mcp_config_paths=_dedup_paths([*override_mcp, *mcp_config_paths]),
        plugins_dir=plugins_dir,
        config_json=config_json,
    )
