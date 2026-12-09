"""Tests for magnitude_subagent.cli_installer and main.py CLI routing."""

from __future__ import annotations

import json
import os
import tomllib
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from magnitude_subagent import main as main_module
from magnitude_subagent.cli_installer import (
    cli_main,
    detect_harnesses,
    install_harness,
    uninstall_harness,
)
from magnitude_subagent.harness_profiles import SUPPORTED_HARNESSES


def test_detect_harnesses_detects_existing_dirs(tmp_path: Path):
    (tmp_path / ".codex").mkdir()
    (tmp_path / ".cursor").mkdir()
    (tmp_path / ".config" / "opencode").mkdir(parents=True)

    detected = {entry["name"]: entry for entry in detect_harnesses(home=tmp_path)}
    assert tuple(detected.keys()) == SUPPORTED_HARNESSES

    assert detected["codex"]["detected"] is True
    assert detected["cursor"]["detected"] is True
    assert detected["opencode"]["detected"] is True
    assert detected["generic"]["detected"] is True

    assert detected["antigravity"]["detected"] is False
    assert detected["claude-code"]["detected"] is False
    assert detected["cline"]["detected"] is False

    assert detected["codex"]["skill_dir"] == str(tmp_path / ".codex" / "skills")
    assert detected["codex"]["mcp_config"] == str(tmp_path / ".codex" / "config.toml")
    assert detected["generic"]["skill_dir"] == str(tmp_path / ".agents" / "skills")
    assert detected["generic"]["mcp_config"] is None


def test_install_claude_code_preserves_existing_creates_bak_and_skill(tmp_path: Path):
    claude_json = tmp_path / ".claude.json"
    original_data = {
        "theme": "dark",
        "mcpServers": {
            "existing-tool": {
                "command": "npx",
                "args": ["-y", "some-tool"],
            }
        },
    }
    claude_json.write_text(json.dumps(original_data, indent=2), encoding="utf-8")

    result = install_harness("claude-code", home=tmp_path)

    assert result["status"] == "installed"
    assert result["harness"] == "claude-code"
    assert result["server_name"] == "maglocal"
    assert result["mcp_config_path"] == str(claude_json)

    backup = tmp_path / ".claude.json.bak"
    assert backup.is_file()
    assert json.loads(backup.read_text(encoding="utf-8")) == original_data

    updated = json.loads(claude_json.read_text(encoding="utf-8"))
    assert updated["theme"] == "dark"
    assert updated["mcpServers"]["existing-tool"] == original_data["mcpServers"]["existing-tool"]
    entry = updated["mcpServers"]["maglocal"]
    assert entry["command"] == "uv"
    assert entry["args"][0] == "--directory"
    assert entry["args"][2:] == ["run", "--no-sync", "magnitude-subagent"]
    assert entry["env"] == {
        "MAGNITUDE_BASE_URL": "http://127.0.0.1:10100/inference/v1",
        "MAGNITUDE_MAX_CONCURRENT_TASKS": "1",
        "MAGNITUDE_HARNESS": "claude-code",
    }

    skill_md = tmp_path / ".claude" / "skills" / "magnitude-subagent" / "SKILL.md"
    assert skill_md.is_file()
    skill_text = skill_md.read_text(encoding="utf-8")
    assert "name: magnitude-subagent" in skill_text
    assert "maglocal" in skill_text


def test_install_cursor_writes_mcp_json_and_skill(tmp_path: Path):
    result = install_harness("cursor", home=tmp_path)

    cursor_mcp = tmp_path / ".cursor" / "mcp.json"
    skill_md = tmp_path / ".cursor" / "skills" / "magnitude-subagent" / "SKILL.md"
    assert result["status"] == "installed"
    assert result["mcp_config_path"] == str(cursor_mcp)
    assert cursor_mcp.is_file()
    assert not (tmp_path / ".cursor" / "mcp.json.bak").exists()

    data = json.loads(cursor_mcp.read_text(encoding="utf-8"))
    assert "maglocal" in data["mcpServers"]
    assert data["mcpServers"]["maglocal"]["env"]["MAGNITUDE_HARNESS"] == "cursor"
    assert skill_md.is_file()


def test_install_opencode_writes_opencode_mcp_format(tmp_path: Path):
    result = install_harness("opencode", home=tmp_path)

    opencode_cfg = tmp_path / ".config" / "opencode" / "opencode.json"
    skill_md = tmp_path / ".config" / "opencode" / "skills" / "magnitude-subagent" / "SKILL.md"
    assert result["status"] == "installed"
    assert result["mcp_config_path"] == str(opencode_cfg)
    assert opencode_cfg.is_file()
    assert skill_md.is_file()

    data = json.loads(opencode_cfg.read_text(encoding="utf-8"))
    entry = data["mcp"]["maglocal"]
    assert entry["type"] == "local"
    assert entry["command"][0] == "uv"
    assert entry["command"][1] == "--directory"
    assert entry["command"][3:] == ["run", "--no-sync", "magnitude-subagent"]
    assert entry["environment"] == {
        "MAGNITUDE_BASE_URL": "http://127.0.0.1:10100/inference/v1",
        "MAGNITUDE_MAX_CONCURRENT_TASKS": "1",
        "MAGNITUDE_HARNESS": "opencode",
    }
    assert entry["enabled"] is True


def test_install_codex_appends_and_updates_toml_cleanly(tmp_path: Path):
    codex_dir = tmp_path / ".codex"
    codex_dir.mkdir()
    config_toml = codex_dir / "config.toml"
    original_toml = (
        '# User Codex config\n'
        'model = "gpt-5"\n\n'
        '[mcp_servers.other_tool]\n'
        'command = "npx"\n'
        'args = ["-y", "other"]\n'
    )
    config_toml.write_text(original_toml, encoding="utf-8")

    server_dir = tmp_path / "custom\\server\\dir"
    result = install_harness("codex", home=tmp_path, server_dir=server_dir)

    assert result["status"] == "installed"
    assert result["mcp_config_path"] == str(config_toml)
    assert (codex_dir / "config.toml.bak").read_text(encoding="utf-8") == original_toml

    content = config_toml.read_text(encoding="utf-8")
    assert "# User Codex config" in content
    parsed = tomllib.loads(content)
    assert parsed["model"] == "gpt-5"
    assert parsed["mcp_servers"]["other_tool"] == {"command": "npx", "args": ["-y", "other"]}
    mag = parsed["mcp_servers"]["maglocal"]
    assert mag["command"] == "uv"
    assert mag["args"] == [
        "--directory",
        str(server_dir.resolve()),
        "run",
        "--no-sync",
        "magnitude-subagent",
    ]
    assert mag["env"] == {
        "MAGNITUDE_BASE_URL": "http://127.0.0.1:10100/inference/v1",
        "MAGNITUDE_MAX_CONCURRENT_TASKS": "1",
        "MAGNITUDE_HARNESS": "codex",
    }

    # Re-installing with a new base_url updates cleanly without duplicate table errors
    install_harness("codex", home=tmp_path, base_url="http://127.0.0.1:10200/inference/v1")
    reparsed = tomllib.loads(config_toml.read_text(encoding="utf-8"))
    assert reparsed["mcp_servers"]["maglocal"]["env"]["MAGNITUDE_BASE_URL"] == (
        "http://127.0.0.1:10200/inference/v1"
    )
    assert reparsed["mcp_servers"]["other_tool"] == {"command": "npx", "args": ["-y", "other"]}

    skill_md = codex_dir / "skills" / "magnitude-subagent" / "SKILL.md"
    assert skill_md.is_file()


def test_install_generic_returns_mcp_snippet_without_mcp_file(tmp_path: Path):
    result = install_harness("generic", home=tmp_path)

    assert result["status"] == "installed"
    assert result["harness"] == "generic"
    assert result["mcp_config_path"] is None
    assert "mcpServers" in result["mcp_snippet"]
    assert result["mcp_snippet"]["mcpServers"]["maglocal"]["env"]["MAGNITUDE_HARNESS"] == "generic"
    assert (tmp_path / ".agents" / "skills" / "magnitude-subagent" / "SKILL.md").is_file()


def test_install_unknown_harness_raises_value_error(tmp_path: Path):
    with pytest.raises(ValueError, match="bogus"):
        install_harness("bogus", home=tmp_path)


def test_dry_run_modifies_zero_files(tmp_path: Path):
    claude_json = tmp_path / ".claude.json"
    claude_json.write_text('{"mcpServers": {"keep": {"command": "x"}}}', encoding="utf-8")

    install_res = install_harness("claude-code", home=tmp_path, dry_run=True)
    assert install_res["status"] == "dry_run"
    assert not (tmp_path / ".claude.json.bak").exists()
    assert not (tmp_path / ".claude" / "skills" / "magnitude-subagent" / "SKILL.md").exists()
    assert json.loads(claude_json.read_text(encoding="utf-8")) == {
        "mcpServers": {"keep": {"command": "x"}}
    }

    uninstall_res = uninstall_harness("claude-code", server_name="keep", home=tmp_path, dry_run=True)
    assert uninstall_res["status"] == "dry_run"
    assert not (tmp_path / ".claude.json.bak").exists()
    assert json.loads(claude_json.read_text(encoding="utf-8")) == {
        "mcpServers": {"keep": {"command": "x"}}
    }


def test_uninstall_harness_json_and_codex_preserve_other_servers(tmp_path: Path):
    # JSON harness (claude-code)
    claude_json = tmp_path / ".claude.json"
    claude_json.write_text(
        json.dumps({"mcpServers": {"other": {"command": "node", "args": ["a.js"]}}}),
        encoding="utf-8",
    )
    install_harness("claude-code", home=tmp_path)
    res_json = uninstall_harness("claude-code", home=tmp_path)

    assert res_json["status"] == "uninstalled"
    assert not (tmp_path / ".claude" / "skills" / "magnitude-subagent").exists()
    data = json.loads(claude_json.read_text(encoding="utf-8"))
    assert "maglocal" not in data["mcpServers"]
    assert data["mcpServers"]["other"] == {"command": "node", "args": ["a.js"]}
    assert (tmp_path / ".claude.json.bak").is_file()

    # OpenCode harness
    opencode_cfg = tmp_path / ".config" / "opencode" / "opencode.json"
    opencode_cfg.parent.mkdir(parents=True, exist_ok=True)
    opencode_cfg.write_text(
        json.dumps({"mcp": {"other": {"type": "local", "command": ["node"]}}}),
        encoding="utf-8",
    )
    install_harness("opencode", home=tmp_path)
    res_oc = uninstall_harness("opencode", home=tmp_path)
    assert res_oc["status"] == "uninstalled"
    oc_data = json.loads(opencode_cfg.read_text(encoding="utf-8"))
    assert "maglocal" not in oc_data["mcp"]
    assert "other" in oc_data["mcp"]

    # Codex TOML harness
    codex_toml = tmp_path / ".codex" / "config.toml"
    codex_toml.parent.mkdir(parents=True, exist_ok=True)
    codex_toml.write_text(
        '[mcp_servers.keep_me]\ncommand = "python"\n\n[mcp_servers.maglocal_extra]\ncommand = "go"\n',
        encoding="utf-8",
    )
    install_harness("codex", home=tmp_path)
    res_codex = uninstall_harness("codex", home=tmp_path)
    assert res_codex["status"] == "uninstalled"
    assert not (tmp_path / ".codex" / "skills" / "magnitude-subagent").exists()
    parsed = tomllib.loads(codex_toml.read_text(encoding="utf-8"))
    assert "maglocal" not in parsed["mcp_servers"]
    assert parsed["mcp_servers"]["keep_me"] == {"command": "python"}
    assert parsed["mcp_servers"]["maglocal_extra"] == {"command": "go"}


def test_cli_main_and_main_run_routing(tmp_path: Path, capsys, monkeypatch):
    rc = cli_main(["harnesses", "--json", "--home", str(tmp_path)])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert len(payload) == len(SUPPORTED_HARNESSES)

    rc_install = cli_main(
        ["install", "cline", "--home", str(tmp_path), "--server-name", "custom_mag"]
    )
    assert rc_install == 0
    capsys.readouterr()
    cline_cfg = json.loads((tmp_path / ".cline" / "mcp_settings.json").read_text(encoding="utf-8"))
    assert "custom_mag" in cline_cfg["mcpServers"]

    rc_uninstall = cli_main(
        ["uninstall", "cline", "--home", str(tmp_path), "--server-name", "custom_mag"]
    )
    assert rc_uninstall == 0
    capsys.readouterr()
    cline_cfg_after = json.loads(
        (tmp_path / ".cline" / "mcp_settings.json").read_text(encoding="utf-8")
    )
    assert "custom_mag" not in cline_cfg_after["mcpServers"]

    # main.run with CLI args delegates to cli_main
    with pytest.raises(SystemExit) as exc:
        main_module.run(["harnesses", "--json", "--home", str(tmp_path)])
    assert exc.value.code == 0
    assert json.loads(capsys.readouterr().out)

    # main.run with no args starts stdio MCP server with zero stdout
    fake_server = MagicMock()
    monkeypatch.setattr(main_module, "create_server", lambda: fake_server)
    main_module.run([])
    fake_server.run.assert_called_once_with(transport="stdio")
    assert capsys.readouterr().out == ""


def test_doctor_reports_checks_and_cli_exit_code(tmp_path, capsys):
    from magnitude_subagent.cli_installer import cli_main, run_doctor

    report = run_doctor(home=tmp_path, base_url="http://127.0.0.1:1", check_magnitude=False)
    assert report["status"] == "ok"
    assert report["sdk_installed"] is True
    assert isinstance(report["harnesses"], list)

    code = cli_main(["doctor", "--json", "--home", str(tmp_path), "--offline"])
    assert code == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["status"] == "ok"


def test_backup_preserves_original_snapshot_across_reinstalls(tmp_path):
    cfg = tmp_path / ".cursor" / "mcp.json"
    cfg.parent.mkdir(parents=True)
    original = '{"mcpServers": {"orig": {"url": "http://localhost:9000"}}}\n'
    cfg.write_text(original, encoding="utf-8")

    install_harness("cursor", home=tmp_path)
    install_harness("cursor", home=tmp_path, server_name="mag2")
    bak = tmp_path / ".cursor" / "mcp.json.bak"
    assert bak.read_text(encoding="utf-8") == original

def test_install_rejects_unmanaged_skill_before_mcp_write(tmp_path: Path):
    skill_path = tmp_path / ".cursor" / "skills" / "magnitude-subagent" / "SKILL.md"
    skill_path.parent.mkdir(parents=True)
    skill_path.write_text("Personal skill", encoding="utf-8")

    with pytest.raises(ValueError, match="SKILL.md"):
        install_harness("cursor", home=tmp_path)

    assert skill_path.read_text(encoding="utf-8") == "Personal skill"
    assert not (tmp_path / ".cursor" / "mcp.json").exists()


@pytest.mark.parametrize(
    ("harness", "config_path", "original"),
    [
        ("cursor", ".cursor/mcp.json", '{"mcpServers": {"maglocal": {"command": "custom"}}}'),
        ("codex", ".codex/config.toml", '[mcp_servers.maglocal]\ncommand = "custom"\n'),
    ],
)
def test_install_rejects_unmanaged_mcp_before_skill_write(
    tmp_path: Path, harness: str, config_path: str, original: str,
):
    config = tmp_path / config_path
    config.parent.mkdir()
    config.write_text(original, encoding="utf-8")

    with pytest.raises(ValueError, match="maglocal"):
        install_harness(harness, home=tmp_path)

    assert config.read_text(encoding="utf-8") == original
    assert not config.with_name(config.name + ".bak").exists()
    assert not (config.parent / "skills").exists()

def test_uninstall_preserves_unmanaged_toml_and_personal_skill(tmp_path: Path):
    config = tmp_path / ".codex" / "config.toml"
    skill = config.parent / "skills" / "magnitude-subagent" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_bytes(b"personal")
    original = b'[mcp_servers."maglocal"]\ncommand = "custom"\n'
    config.write_bytes(original)

    result = uninstall_harness("codex", home=tmp_path)

    assert not result["skill_removed"]
    assert not result["mcp_removed"]
    assert skill.read_bytes() == b"personal"
    assert config.read_bytes() == original
    assert not config.with_name("config.toml.bak").exists()


def test_uninstall_preserves_changed_managed_skill_and_entry(tmp_path: Path):
    paths = install_harness("cursor", home=tmp_path)
    skill = Path(paths["skill_path"])
    config = Path(paths["mcp_config_path"])
    skill.write_bytes(b"edited skill")
    data = json.loads(config.read_bytes())
    data["mcpServers"]["maglocal"]["command"] = "custom"
    updated = json.dumps(data).encode()
    config.write_bytes(updated)

    result = uninstall_harness("cursor", home=tmp_path)

    assert not result["skill_removed"]
    assert not result["mcp_removed"]
    assert skill.read_bytes() == b"edited skill"
    assert config.read_bytes() == updated
    with pytest.raises(ValueError, match="SKILL.md"):
        install_harness("cursor", home=tmp_path)


def test_modified_managed_entry_blocks_reinstall_without_changing_skill(tmp_path: Path):
    paths = install_harness("codex", home=tmp_path)
    skill = Path(paths["skill_path"])
    installed_skill = skill.read_bytes()
    config = Path(paths["mcp_config_path"])
    modified = config.read_bytes().replace(b'command = "uv"', b'command = "custom"')
    config.write_bytes(modified)

    with pytest.raises(ValueError, match="maglocal"):
        install_harness("codex", home=tmp_path, base_url="http://127.0.0.1:10200")

    assert skill.read_bytes() == installed_skill
    assert config.read_bytes() == modified


def test_uninstall_preserves_extra_files_and_adjacent_toml_bytes(tmp_path: Path):
    config = tmp_path / ".codex" / "config.toml"
    config.parent.mkdir()
    original = b'# Original settings\r\n\r\n\r\nmodel = "test"\r\n'
    config.write_bytes(original)
    paths = install_harness("codex", home=tmp_path, server_name="quoted.server")
    skill = Path(paths["skill_path"])
    personal = skill.with_name("notes.txt")
    personal.write_bytes(b"personal")
    adjacent = b'\r\n# Added later\r\n[mcp_servers."quoted.server-extra"]\r\ncommand = "test"\r\n'
    config.write_bytes(config.read_bytes() + adjacent)

    preview = uninstall_harness("codex", home=tmp_path, server_name="quoted.server", dry_run=True)
    assert preview["skill_removed"] and preview["mcp_removed"]
    assert skill.is_file()

    result = uninstall_harness("codex", home=tmp_path, server_name="quoted.server")

    assert result["skill_removed"] and result["mcp_removed"]
    assert not skill.exists()
    assert personal.read_bytes() == b"personal"
    assert config.read_bytes() == original + adjacent


@pytest.mark.parametrize("linked_target", ["skill", "mcp"])
def test_install_and_uninstall_refuse_linked_paths(tmp_path: Path, linked_target: str):
    home = tmp_path / "home"
    home.mkdir()
    config = home / ".cursor" / "mcp.json"
    skill = home / ".cursor" / "skills" / "magnitude-subagent" / "SKILL.md"
    path = skill.parent if linked_target == "skill" else config
    path.parent.mkdir(parents=True)
    outside = tmp_path / "outside"
    if linked_target == "skill":
        outside.mkdir()
        protected = outside / "SKILL.md"
    else:
        protected = outside
    protected.write_bytes(b"user data")
    if os.name == "nt" and linked_target == "skill":
        from _winapi import CreateJunction

        CreateJunction(str(outside), str(path))
    elif os.name == "nt":
        path.hardlink_to(outside)
    else:
        path.symlink_to(outside, target_is_directory=linked_target == "skill")

    with pytest.raises(ValueError, match="Unsafe installation path"):
        install_harness("cursor", home=home)
    result = uninstall_harness("cursor", home=home)

    assert not result["skill_removed"] and not result["mcp_removed"]
    assert path.samefile(outside)
    assert protected.read_bytes() == b"user data"

def test_uninstall_removes_managed_skill_when_config_is_edited_to_invalid_json(tmp_path: Path):
    paths = install_harness("cursor", home=tmp_path)
    skill = Path(paths["skill_path"])
    config = Path(paths["mcp_config_path"])
    modified = b'{"mcpServers":'
    config.write_bytes(modified)

    result = uninstall_harness("cursor", home=tmp_path)

    assert result["skill_removed"]
    assert not result["mcp_removed"]
    assert not skill.exists()
    assert config.read_bytes() == modified

def test_install_failure_before_ownership_write_restores_previous_targets(tmp_path, monkeypatch):
    from magnitude_subagent.cli_installer import install_harness

    cfg = tmp_path / ".cursor" / "mcp.json"
    cfg.parent.mkdir()
    original = b'{"mcpServers":{"other":{"command":"other"}}}\n'
    cfg.write_bytes(original)
    write_bytes = Path.write_bytes

    def reject_ownership(self, content):
        if self.name == ".magnitude-subagent-install.json":
            raise PermissionError("test ownership write failure")
        return write_bytes(self, content)

    monkeypatch.setattr(Path, "write_bytes", reject_ownership)
    with pytest.raises(PermissionError, match="test ownership write failure"):
        install_harness("cursor", home=tmp_path)
    assert cfg.read_bytes() == original
    assert not list(tmp_path.rglob("SKILL.md"))
