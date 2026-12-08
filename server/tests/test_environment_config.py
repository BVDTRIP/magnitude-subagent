from __future__ import annotations

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_environment_json_exists_and_uses_frozen_uv_sync() -> None:
    env_path = REPO_ROOT / ".agents" / "environment.json"
    data = json.loads(env_path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    install_cmd = data.get("install")
    assert isinstance(install_cmd, str) and install_cmd.strip()
    assert "uv --directory server sync --frozen --dev" in install_cmd
    assert "npm --prefix ui-src ci --no-audit --no-fund" in install_cmd
    assert "magnitude-subagent doctor --offline" in install_cmd
    assert "command -v uv" in install_cmd


def test_environment_json_has_no_secrets_or_personal_paths() -> None:
    raw = (REPO_ROOT / ".agents" / "environment.json").read_text(encoding="utf-8")
    for forbidden in ("C:\\Users\\", "/Users/", "/home/", "ghp_", "gho_", "sk-", "AIza"):
        assert forbidden not in raw


def test_skills_and_plugins_json_are_portable_dicts() -> None:
    for rel in (".agents/skills.json", ".agents/plugins.json"):
        data = json.loads((REPO_ROOT / rel).read_text(encoding="utf-8"))
        assert isinstance(data, dict)
        entries = data.get("entries")
        assert isinstance(entries, list) and len(entries) >= 1
        for entry in entries:
            path = entry.get("path")
            assert isinstance(path, str) and path.strip()
            assert ":\\" not in path


def test_repo_native_remote_skill_exists_with_frontmatter() -> None:
    skill_md = REPO_ROOT / ".agents" / "skills" / "magnitude-subagent-dev" / "SKILL.md"
    text = skill_md.read_text(encoding="utf-8")
    assert text.startswith("---\n")
    assert "name: magnitude-subagent-dev" in text
    assert "description:" in text
