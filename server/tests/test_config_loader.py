"""Tests for magnitude_subagent.config_loader."""

from __future__ import annotations

import json

import pytest
from google.antigravity import types

from magnitude_subagent.config_loader import (
    load_allowlisted_mcp_servers,
    resolve_skills_paths,
)


def test_skills_none_loads_only_workspace_skills(tmp_path):
    ws_skills = tmp_path / "ws" / ".agents" / "skills"
    (ws_skills / "my-skill").mkdir(parents=True)
    (ws_skills / "my-skill" / "SKILL.md").write_text("---\nname: my-skill\n---")
    global_skills = tmp_path / "global_skills"
    (global_skills / "other").mkdir(parents=True)
    (global_skills / "other" / "SKILL.md").write_text("---\nname: other\n---")

    paths = resolve_skills_paths(None, str(tmp_path / "ws"), [global_skills])
    assert paths == [str(ws_skills)]


def test_skills_empty_list_disables_all_skills(tmp_path):
    ws_skills = tmp_path / "ws" / ".agents" / "skills"
    (ws_skills / "my-skill").mkdir(parents=True)
    (ws_skills / "my-skill" / "SKILL.md").write_text("---\nname: my-skill\n---")
    assert resolve_skills_paths([], str(tmp_path / "ws"), []) == []


def test_skills_explicit_resolves_named_global_skill(tmp_path):
    global_skills = tmp_path / "global_skills"
    target = global_skills / "ponytail"
    target.mkdir(parents=True)
    (target / "SKILL.md").write_text("---\nname: ponytail\n---")

    paths = resolve_skills_paths(["ponytail"], None, [global_skills])
    assert paths == [str(target)]


def test_skills_unknown_name_raises_value_error(tmp_path):
    with pytest.raises(ValueError, match="nonexistent-skill"):
        resolve_skills_paths(["nonexistent-skill"], None, [tmp_path])


def test_mcp_allowlist_strips_self_to_prevent_recursion(tmp_path, capsys):
    cfg = tmp_path / "mcp_config.json"
    cfg.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "magnitude-subagent": {"command": "uv", "args": ["run"]},
                    "context7": {"url": "http://localhost:8080/mcp"},
                }
            }
        )
    )
    servers = load_allowlisted_mcp_servers(
        ["magnitude-subagent", "context7"],
        global_mcp_config=cfg,
        plugins_dir=tmp_path / "plugins",
    )
    assert len(servers) == 1
    assert isinstance(servers[0], types.McpStreamableHttpServer)
    assert servers[0].name == "context7"
    assert "magnitude-subagent" in capsys.readouterr().err


def test_mcp_allowlist_maps_stdio_and_plugin_servers(tmp_path):
    cfg = tmp_path / "mcp_config.json"
    cfg.write_text(json.dumps({"mcpServers": {}}))
    plugin_dir = tmp_path / "plugins" / "my-plugin"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "mcp_config.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "helper": {
                        "command": "python",
                        "args": ["helper.py"],
                        "env": {"FOO": "bar"},
                    }
                }
            }
        )
    )
    servers = load_allowlisted_mcp_servers(
        ["helper"], global_mcp_config=cfg, plugins_dir=tmp_path / "plugins"
    )
    assert len(servers) == 1
    assert isinstance(servers[0], types.McpStdioServer)
    assert servers[0].name == "helper"
    assert servers[0].command == "python"
    assert servers[0].args == ["helper.py"]


def test_mcp_allowlist_unknown_server_raises_value_error(tmp_path):
    cfg = tmp_path / "mcp_config.json"
    cfg.write_text(json.dumps({"mcpServers": {}}))
    with pytest.raises(ValueError, match="ghost-server"):
        load_allowlisted_mcp_servers(
            ["ghost-server"], global_mcp_config=cfg, plugins_dir=tmp_path / "plugins"
        )


def test_mcp_allowlist_expands_plugin_root_variable(tmp_path):
    cfg = tmp_path / "mcp_config.json"
    cfg.write_text(json.dumps({"mcpServers": {}}))
    plugin_dir = tmp_path / "plugins" / "rea-craft"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "mcp_config.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "rea-craft": {
                        "command": "node",
                        "args": ["${PLUGIN_ROOT}/dist/cli.js"],
                        "env": {"ROOT": "${PLUGIN_ROOT}"},
                    }
                }
            }
        )
    )
    servers = load_allowlisted_mcp_servers(
        ["rea-craft"], global_mcp_config=cfg, plugins_dir=tmp_path / "plugins"
    )
    assert len(servers) == 1
    assert servers[0].args == [f"{plugin_dir}/dist/cli.js"]
    assert servers[0].env == {"ROOT": str(plugin_dir)}


def test_mcp_allowlist_strips_case_and_aliased_self_command(tmp_path, capsys):
    cfg = tmp_path / "mcp_config.json"
    cfg.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "MAGLOCAL": {"command": "uv", "args": ["run", "other"]},
                    "my-custom-alias": {
                        "command": "uv",
                        "args": ["--directory", "/x", "run", "magnitude-subagent"],
                    },
                    "safe-srv": {"url": "http://localhost:8080/mcp"},
                }
            }
        )
    )
    servers = load_allowlisted_mcp_servers(
        ["MAGLOCAL", "my-custom-alias", "safe-srv"],
        global_mcp_config=cfg,
        plugins_dir=tmp_path / "plugins",
    )
    assert [s.name for s in servers] == ["safe-srv"]
    err = capsys.readouterr().err
    assert "MAGLOCAL" in err and "my-custom-alias" in err


def test_named_skill_not_shadowed_by_cwd_folder_without_skill_md(tmp_path, monkeypatch):
    cwd_dir = tmp_path / "cwd"
    (cwd_dir / "ponytail").mkdir(parents=True)  # plain folder, NOT a skill
    monkeypatch.chdir(cwd_dir)

    global_skills = tmp_path / "global_skills"
    real_skill = global_skills / "ponytail"
    real_skill.mkdir(parents=True)
    (real_skill / "SKILL.md").write_text("---\nname: ponytail\n---")

    paths = resolve_skills_paths(["ponytail"], None, [global_skills])
    assert paths == [str(real_skill)]


