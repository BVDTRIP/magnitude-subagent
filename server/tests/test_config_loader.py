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
        ["rea-craft"], global_mcp_config=cfg, plugins_dir=tmp_path / "plugins",
        config_json=cfg,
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


def test_cline_disabled_server_and_underscore_cmd_self_stripped(tmp_path, capsys):
    cfg = tmp_path / "mcp_settings.json"
    cfg.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "disabled-srv": {"command": "node", "args": ["a.js"], "disabled": True},
                    "alias-bin": {"command": "/usr/local/bin/magnitude_subagent", "args": []},
                    "ok-srv": {"url": "http://localhost:8080/mcp"},
                }
            }
        )
    )
    with pytest.raises(ValueError, match="disabled-srv"):
        load_allowlisted_mcp_servers(["disabled-srv"], global_mcp_config=cfg, plugins_dir=tmp_path / "p")

    servers = load_allowlisted_mcp_servers(
        ["alias-bin", "ok-srv"], global_mcp_config=cfg, plugins_dir=tmp_path / "p"
    )
    assert [s.name for s in servers] == ["ok-srv"]
    assert "alias-bin" in capsys.readouterr().err



def test_mcp_allowlist_loads_codex_toml_and_skips_disabled_and_self(tmp_path, capsys):
    toml_cfg = tmp_path / "config.toml"
    toml_cfg.write_text(
        """
[mcp_servers.maglocal]
command = "uv"
args = ["run", "magnitude-subagent"]

[mcp_servers.disabled_srv]
command = "node"
args = ["disabled.js"]
enabled = false

[mcp_servers.docs]
command = "python"
args = ["docs_server.py"]

[mcp_servers.docs.env]
API_KEY = "secret"

[mcp_servers.remote]
url = "http://localhost:9000/mcp"
""",
        encoding="utf-8",
    )

    servers = load_allowlisted_mcp_servers(
        ["maglocal", "docs", "remote"],
        mcp_config_paths=[toml_cfg],
    )
    assert len(servers) == 2
    assert isinstance(servers[0], types.McpStdioServer)
    assert servers[0].name == "docs"
    assert servers[0].command == "python"
    assert servers[0].args == ["docs_server.py"]
    assert servers[0].env == {"API_KEY": "secret"}

    assert isinstance(servers[1], types.McpStreamableHttpServer)
    assert servers[1].name == "remote"
    assert servers[1].url == "http://localhost:9000/mcp"

    assert "maglocal" in capsys.readouterr().err

    with pytest.raises(ValueError, match="disabled_srv"):
        load_allowlisted_mcp_servers(
            ["disabled_srv"],
            mcp_config_paths=[toml_cfg],
        )


def test_codex_https_env_auth_is_resolved_only_for_selected_server(tmp_path, monkeypatch):
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        '''
[mcp_servers.remote]
url = "https://mcp.example.com/mcp"
bearer_token_env_var = "REMOTE_TOKEN"
env_http_headers = { X_API_Key = "REMOTE_KEY" }
http_headers = { Authorization = "Custom explicit auth" }

[mcp_servers.insecure]
url = "http://mcp.example.com/mcp"
bearer_token_env_var = "REMOTE_TOKEN"
''',
        encoding="utf-8",
    )
    monkeypatch.setenv("REMOTE_TOKEN", "secret-token")
    monkeypatch.setenv("REMOTE_KEY", "secret-key")

    [server] = load_allowlisted_mcp_servers(["remote"], mcp_config_paths=[cfg])
    assert server.headers == {
        "Authorization": "Custom explicit auth",
        "X_API_Key": "secret-key",
    }
    with pytest.raises(ValueError, match="require HTTPS"):
        load_allowlisted_mcp_servers(["insecure"], mcp_config_paths=[cfg])


def test_codex_https_env_auth_requires_configured_environment_variable(tmp_path, monkeypatch):
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        '[mcp_servers.remote]\nurl = "https://mcp.example.com/mcp"\nbearer_token_env_var = "MISSING_TOKEN"\n',
        encoding="utf-8",
    )
    monkeypatch.delenv("MISSING_TOKEN", raising=False)
    with pytest.raises(ValueError, match="MISSING_TOKEN"):
        load_allowlisted_mcp_servers(["remote"], mcp_config_paths=[cfg])


def test_mcp_allowlist_loads_opencode_json_mcp_key(tmp_path, capsys):
    opencode_cfg = tmp_path / "opencode.json"
    opencode_cfg.write_text(
        json.dumps(
            {
                "mcp": {
                    "local-fs": {
                        "type": "local",
                        "command": ["npx", "-y", "fs-server"],
                        "environment": {"ROOT": "/workspace"},
                        "enabled": True,
                    },
                    "remote-api": {
                        "type": "remote",
                        "url": "https://mcp.example.com/http",
                        "headers": {"Authorization": "Bearer tok"},
                    },
                    "off-srv": {
                        "type": "local",
                        "command": ["node", "off.js"],
                        "enabled": False,
                    },
                    "alias-self": {
                        "type": "local",
                        "command": ["uv", "run", "magnitude-subagent"],
                    },
                }
            }
        ),
        encoding="utf-8",
    )

    servers = load_allowlisted_mcp_servers(
        ["alias-self", "local-fs", "remote-api"],
        mcp_config_paths=[opencode_cfg],
    )
    assert len(servers) == 2
    assert isinstance(servers[0], types.McpStdioServer)
    assert servers[0].name == "local-fs"
    assert servers[0].command == "npx"
    assert servers[0].args == ["-y", "fs-server"]
    assert servers[0].env == {"ROOT": "/workspace"}

    assert isinstance(servers[1], types.McpStreamableHttpServer)
    assert servers[1].name == "remote-api"
    assert servers[1].url == "https://mcp.example.com/http"
    assert servers[1].headers == {"Authorization": "Bearer tok"}

    assert "alias-self" in capsys.readouterr().err

    with pytest.raises(ValueError, match="off-srv"):
        load_allowlisted_mcp_servers(["off-srv"], mcp_config_paths=[opencode_cfg])


def test_mcp_allowlist_loads_claude_code_json(tmp_path, monkeypatch):
    claude_json = tmp_path / ".claude.json"
    claude_json.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "claude-tool": {
                        "command": "node",
                        "args": ["tool.js"],
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    monkeypatch.setenv("MAGNITUDE_HARNESS", "claude-code")

    servers = load_allowlisted_mcp_servers(["claude-tool"])
    assert len(servers) == 1
    assert isinstance(servers[0], types.McpStdioServer)
    assert servers[0].name == "claude-tool"
    assert servers[0].command == "node"
    assert servers[0].args == ["tool.js"]


def test_resolve_codex_skill_by_name_with_magnitude_harness(tmp_path, monkeypatch):
    codex_skill = tmp_path / ".codex" / "skills" / "codex-helper"
    codex_skill.mkdir(parents=True)
    (codex_skill / "SKILL.md").write_text("---\nname: codex-helper\n---", encoding="utf-8")

    antigravity_skill = tmp_path / ".gemini" / "config" / "skills" / "agy-only"
    antigravity_skill.mkdir(parents=True)
    (antigravity_skill / "SKILL.md").write_text("---\nname: agy-only\n---", encoding="utf-8")

    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    monkeypatch.setenv("MAGNITUDE_HARNESS", "codex")

    paths = resolve_skills_paths(["codex-helper"], None)
    assert paths == [str(codex_skill)]

    with pytest.raises(ValueError, match="agy-only"):
        resolve_skills_paths(["agy-only"], None)


def test_skills_none_discovers_multi_harness_workspace_dirs_deduped(tmp_path):
    ws = tmp_path / "ws"
    agents_skills = ws / ".agents" / "skills"
    claude_skills = ws / ".claude" / "skills"
    cursor_skills = ws / ".cursor" / "skills"
    codex_skills = ws / ".codex" / "skills"
    for d in (agents_skills, claude_skills, cursor_skills, codex_skills):
        d.mkdir(parents=True)

    paths = resolve_skills_paths(None, str(ws))
    assert paths == [
        str(agents_skills),
        str(claude_skills),
        str(cursor_skills),
        str(codex_skills),
    ]





def test_explicit_http_header_wins_independent_of_case(monkeypatch, tmp_path):
    monkeypatch.delenv("MAGNITUDE_UNUSED_TEST_BEARER", raising=False)
    config = tmp_path / "mcp.json"
    config.write_text(json.dumps({"mcpServers": {"example": {
        "url": "https://example.test/mcp",
        "headers": {"authorization": "Bearer fixture"},
        "bearer_token_env_var": "MAGNITUDE_UNUSED_TEST_BEARER",
    }}}), encoding="utf-8")
    [server] = load_allowlisted_mcp_servers(["example"], mcp_config_paths=[config])
    assert server.headers == {"authorization": "Bearer fixture"}
