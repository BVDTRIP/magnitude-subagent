"""Tests for magnitude_subagent.harness_profiles."""

from __future__ import annotations

import os
from dataclasses import FrozenInstanceError

import pytest

from magnitude_subagent.harness_profiles import (
    SUPPORTED_HARNESSES,
    HarnessProfile,
    get_active_harness_profile,
    get_harness_profile,
)


def test_supported_harnesses_constant():
    assert SUPPORTED_HARNESSES == (
        "antigravity",
        "codex",
        "claude-code",
        "cursor",
        "opencode",
        "cline",
        "generic",
    )


def test_get_harness_profile_all_seven(tmp_path):
    expected = {
        "antigravity": HarnessProfile(
            name="antigravity",
            skill_roots=(
                tmp_path / ".gemini" / "config" / "skills",
                tmp_path / ".agents" / "skills",
            ),
            mcp_config_paths=(tmp_path / ".gemini" / "config" / "mcp_config.json",),
            plugins_dir=tmp_path / ".gemini" / "config" / "plugins",
            config_json=tmp_path / ".gemini" / "config" / "config.json",
        ),
        "codex": HarnessProfile(
            name="codex",
            skill_roots=(
                tmp_path / ".codex" / "skills",
                tmp_path / ".agents" / "skills",
            ),
            mcp_config_paths=(tmp_path / ".codex" / "config.toml",),
            plugins_dir=None,
            config_json=None,
        ),
        "claude-code": HarnessProfile(
            name="claude-code",
            skill_roots=(
                tmp_path / ".claude" / "skills",
                tmp_path / ".agents" / "skills",
            ),
            mcp_config_paths=(
                tmp_path / ".claude.json",
                tmp_path / ".claude" / "settings.json",
            ),
            plugins_dir=None,
            config_json=None,
        ),
        "cursor": HarnessProfile(
            name="cursor",
            skill_roots=(
                tmp_path / ".cursor" / "skills",
                tmp_path / ".agents" / "skills",
            ),
            mcp_config_paths=(tmp_path / ".cursor" / "mcp.json",),
            plugins_dir=None,
            config_json=None,
        ),
        "opencode": HarnessProfile(
            name="opencode",
            skill_roots=(
                tmp_path / ".config" / "opencode" / "skills",
                tmp_path / ".agents" / "skills",
            ),
            mcp_config_paths=(tmp_path / ".config" / "opencode" / "opencode.json",),
            plugins_dir=None,
            config_json=None,
        ),
        "cline": HarnessProfile(
            name="cline",
            skill_roots=(
                tmp_path / ".cline" / "skills",
                tmp_path / ".agents" / "skills",
            ),
            mcp_config_paths=(tmp_path / ".cline" / "mcp_settings.json",),
            plugins_dir=None,
            config_json=None,
        ),
        "generic": HarnessProfile(
            name="generic",
            skill_roots=(tmp_path / ".agents" / "skills",),
            mcp_config_paths=(),
            plugins_dir=None,
            config_json=None,
        ),
    }

    for harness in SUPPORTED_HARNESSES:
        profile = get_harness_profile(harness, home=tmp_path)
        assert profile == expected[harness]

    with pytest.raises(FrozenInstanceError):
        expected["generic"].name = "mutated"  # type: ignore[misc]


def test_get_harness_profile_unknown_raises_value_error(tmp_path):
    with pytest.raises(ValueError, match="unknown-harness"):
        get_harness_profile("unknown-harness", home=tmp_path)


@pytest.mark.parametrize("harness_value", ["codex", "CoDeX"])
def test_active_harness_profile_codex_strict(tmp_path, harness_value):
    profile = get_active_harness_profile(
        env={"MAGNITUDE_HARNESS": harness_value},
        home=tmp_path,
    )
    assert profile.name == "codex"
    assert profile.skill_roots == (
        tmp_path / ".codex" / "skills",
        tmp_path / ".agents" / "skills",
    )
    assert profile.mcp_config_paths == (tmp_path / ".codex" / "config.toml",)
    assert profile.plugins_dir is None
    assert profile.config_json is None
    assert tmp_path / ".gemini" / "config" / "skills" not in profile.skill_roots
    assert tmp_path / ".gemini" / "config" / "mcp_config.json" not in profile.mcp_config_paths


@pytest.mark.parametrize("env_map", [{}, {"MAGNITUDE_HARNESS": ""}, {"MAGNITUDE_HARNESS": "auto"}])
def test_active_harness_profile_auto_discovers_existing_paths(tmp_path, env_map):
    codex_skills = tmp_path / ".codex" / "skills"
    codex_skills.mkdir(parents=True)
    codex_toml = tmp_path / ".codex" / "config.toml"
    codex_toml.write_text("", encoding="utf-8")

    claude_json = tmp_path / ".claude.json"
    claude_json.write_text("{}", encoding="utf-8")

    cursor_skills = tmp_path / ".cursor" / "skills"
    cursor_skills.mkdir(parents=True)

    profile = get_active_harness_profile(env=env_map, home=tmp_path)

    assert profile.skill_roots == (
        tmp_path / ".gemini" / "config" / "skills",
        tmp_path / ".agents" / "skills",
        codex_skills,
        cursor_skills,
    )
    assert profile.mcp_config_paths == (
        tmp_path / ".gemini" / "config" / "mcp_config.json",
        codex_toml,
        claude_json,
    )
    assert profile.plugins_dir == tmp_path / ".gemini" / "config" / "plugins"
    assert profile.config_json == tmp_path / ".gemini" / "config" / "config.json"


def test_active_harness_profile_env_overrides_prepend_and_dedup(tmp_path):
    extra_skills_1 = tmp_path / "custom_skills_1"
    extra_skills_2 = tmp_path / ".agents" / "skills"
    extra_mcp_1 = tmp_path / "custom_mcp.toml"
    extra_mcp_2 = tmp_path / ".codex" / "config.toml"

    profile = get_active_harness_profile(
        env={
            "MAGNITUDE_HARNESS": "codex",
            "MAGNITUDE_SKILL_ROOTS": f"{extra_skills_1}{os.pathsep} {extra_skills_2} {os.pathsep}",
            "MAGNITUDE_MCP_CONFIG_PATHS": f"{extra_mcp_1}{os.pathsep}{extra_mcp_2}",
        },
        home=tmp_path,
    )

    assert profile.skill_roots == (
        extra_skills_1,
        extra_skills_2,
        tmp_path / ".codex" / "skills",
    )
    assert profile.mcp_config_paths == (
        extra_mcp_1,
        extra_mcp_2,
    )
