"""Multi-harness CLI installer and uninstaller for magnitude-subagent."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import tomllib
from pathlib import Path
from typing import Any

from magnitude_subagent.harness_profiles import SUPPORTED_HARNESSES, get_harness_profile

DEFAULT_BASE_URL = "http://127.0.0.1:10100/inference/v1"
_JSON_MCP_HARNESSES = frozenset({"antigravity", "claude-code", "cursor", "cline"})
_BARE_TOML_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def _resolve_home(home: Path | None) -> Path:
    return Path(home) if home is not None else Path.home()


def _resolve_server_dir(server_dir: Path | None) -> Path:
    if server_dir is not None:
        return Path(server_dir).resolve()
    return Path(__file__).resolve().parents[2]


def _harness_detected(harness: str, base_home: Path) -> bool:
    if harness == "generic":
        return True
    if harness == "antigravity":
        return (base_home / ".gemini").exists()
    if harness == "codex":
        return (base_home / ".codex").exists()
    if harness == "claude-code":
        return (base_home / ".claude").exists() or (base_home / ".claude.json").exists()
    if harness == "cursor":
        return (base_home / ".cursor").exists()
    if harness == "opencode":
        return (base_home / ".config" / "opencode").exists()
    if harness == "cline":
        return (base_home / ".cline").exists()
    return False


def detect_harnesses(home: Path | None = None) -> list[dict[str, Any]]:
    """Detect supported harnesses and return their primary skill/MCP config paths."""
    base_home = _resolve_home(home)
    entries: list[dict[str, Any]] = []
    for harness in SUPPORTED_HARNESSES:
        profile = get_harness_profile(harness, home=base_home)
        entries.append(
            {
                "name": harness,
                "detected": _harness_detected(harness, base_home),
                "skill_dir": str(profile.skill_roots[0]),
                "mcp_config": str(profile.mcp_config_paths[0]) if profile.mcp_config_paths else None,
            }
        )
    return entries


def _render_skill_md(harness: str, server_name: str, base_url: str) -> str:
    return (
        "---\n"
        "name: magnitude-subagent\n"
        "description: Delegate coding, research, analysis, or general tasks on demand to local "
        f"Magnitude models via the `{server_name}` MCP server ({harness}). Use when asked to run "
        "a task on Magnitude or delegate work to a local model.\n"
        "---\n\n"
        f"# Magnitude Subagent Delegation ({harness})\n\n"
        f"Use the `{server_name}` MCP server tools to delegate tasks to local models served by "
        f"Magnitude (`{base_url}`).\n\n"
        "## Workflow\n\n"
        f"1. **Check active model:** call `magnitude_status` on `{server_name}` to verify Magnitude is reachable and see which model is loaded.\n"
        "2. **Switch model only if requested:** call `magnitude_load_model(model_id)` or pass `auto_load=True` only when explicitly asked to switch models.\n"
        "3. **Invoke the subagent:** call `magnitude_invoke_subagent(...)` with `prompt`, absolute `workspace` (required for `coding`, recommended for `readonly`), `mode` (`\"coding\"`, `\"readonly\"`, or `\"chat\"`), `profile` (`\"lightweight\"` or `\"full\"`), optional `skills` (omit to auto-load workspace `.agents`/`.claude`/`.cursor`/`.codex` skills), optional `mcp_servers`, and optional `enable_subagents=True` with `max_subagent_depth` (`1..3`) to let the local Magnitude subagent spawn child Magnitude subagents (`researcher`, `reviewer`, `coder`).\n"
        "4. **Poll long-running tasks:** if `status` is `\"running\"`, call `magnitude_task_status(task_id, wait_seconds=30)` until finished, or `magnitude_cancel_task(task_id)` to abort.\n"
        "5. **Continue or inspect:** call `magnitude_send_message(conversation_id, message)` to continue a session, or `magnitude_open_chat(conversation_id?)` to inspect saved transcripts.\n"
    )


def _backup_file(path: Path) -> Path:
    backup = path.with_name(f"{path.name}.bak")
    if not backup.exists():
        shutil.copy2(path, backup)
    return backup


def _load_json_dict(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    text = path.read_text(encoding="utf-8-sig")
    if not text.strip():
        return {}
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"Expected top-level JSON object in '{path}'.")
    return data


def _write_json_dict(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _toml_key(key: str) -> str:
    return key if _BARE_TOML_KEY_RE.fullmatch(key) else json.dumps(key, ensure_ascii=False)


def _parse_toml_table_header(line: str) -> dict[str, Any] | None:
    stripped = line.lstrip()
    if not stripped.startswith("["):
        return None
    try:
        parsed = tomllib.loads(stripped)
    except tomllib.TOMLDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _remove_codex_server_section(text: str, server_name: str) -> tuple[str, bool]:
    kept_lines: list[str] = []
    in_target_section = False
    removed = False

    for line in text.splitlines(keepends=True):
        header = _parse_toml_table_header(line)
        if header is not None:
            mcp_servers = header.get("mcp_servers")
            if (
                set(header.keys()) == {"mcp_servers"}
                and isinstance(mcp_servers, dict)
                and server_name in mcp_servers
            ):
                in_target_section = True
                removed = True
                continue
            in_target_section = False
        if in_target_section:
            continue
        kept_lines.append(line)

    cleaned = "".join(kept_lines)
    # Collapse runs of 3+ newlines caused by removing a middle section.
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    if cleaned.strip():
        cleaned = cleaned.rstrip() + "\n"
        tomllib.loads(cleaned)
    else:
        cleaned = ""
    return cleaned, removed


def _render_codex_server_block(server_name: str, args: list[str], env: dict[str, str]) -> str:
    key = _toml_key(server_name)
    args_literal = "[" + ", ".join(json.dumps(arg, ensure_ascii=False) for arg in args) + "]"
    lines = [
        f"[mcp_servers.{key}]",
        'command = "uv"',
        f"args = {args_literal}",
        "",
        f"[mcp_servers.{key}.env]",
    ]
    for env_key, env_val in env.items():
        lines.append(f"{_toml_key(env_key)} = {json.dumps(env_val, ensure_ascii=False)}")
    return "\n".join(lines) + "\n"


def install_harness(
    harness: str,
    *,
    server_name: str = "maglocal",
    base_url: str = DEFAULT_BASE_URL,
    home: Path | None = None,
    server_dir: Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Install magnitude-subagent skill and MCP config entry for a supported harness."""
    base_home = _resolve_home(home)
    profile = get_harness_profile(harness, home=base_home)
    normalized = profile.name
    resolved_server_dir = _resolve_server_dir(server_dir)

    args = ["--directory", str(resolved_server_dir), "run", "--no-sync", "magnitude-subagent"]
    env = {
        "MAGNITUDE_BASE_URL": base_url,
        "MAGNITUDE_MAX_CONCURRENT_TASKS": "1",
        "MAGNITUDE_HARNESS": normalized,
    }

    skill_path = profile.skill_roots[0] / "magnitude-subagent" / "SKILL.md"
    mcp_config_path = profile.mcp_config_paths[0] if profile.mcp_config_paths else None

    if normalized == "opencode":
        opencode_entry: dict[str, Any] = {
            "type": "local",
            "command": ["uv", *args],
            "environment": env,
            "enabled": True,
        }
        mcp_snippet: dict[str, Any] = {"mcp": {server_name: opencode_entry}}
    elif normalized == "codex":
        codex_entry: dict[str, Any] = {
            "command": "uv",
            "args": args,
            "env": env,
        }
        mcp_snippet = {"mcp_servers": {server_name: codex_entry}}
    else:
        std_entry: dict[str, Any] = {
            "command": "uv",
            "args": args,
            "env": env,
        }
        mcp_snippet = {"mcpServers": {server_name: std_entry}}

    if not dry_run:
        skill_path.parent.mkdir(parents=True, exist_ok=True)
        skill_path.write_text(
            _render_skill_md(normalized, server_name, base_url),
            encoding="utf-8",
        )

        if mcp_config_path is not None:
            if mcp_config_path.exists():
                _backup_file(mcp_config_path)

            if normalized in _JSON_MCP_HARNESSES:
                data = _load_json_dict(mcp_config_path)
                servers = data.get("mcpServers")
                if not isinstance(servers, dict):
                    servers = {}
                    data["mcpServers"] = servers
                servers[server_name] = mcp_snippet["mcpServers"][server_name]
                _write_json_dict(mcp_config_path, data)
            elif normalized == "opencode":
                data = _load_json_dict(mcp_config_path)
                servers = data.get("mcp")
                if not isinstance(servers, dict):
                    servers = {}
                    data["mcp"] = servers
                servers[server_name] = mcp_snippet["mcp"][server_name]
                _write_json_dict(mcp_config_path, data)
            elif normalized == "codex":
                existing = (
                    mcp_config_path.read_text(encoding="utf-8-sig")
                    if mcp_config_path.is_file()
                    else ""
                )
                cleaned, _ = _remove_codex_server_section(existing, server_name)
                block = _render_codex_server_block(server_name, args, env)
                updated = f"{cleaned.rstrip()}\n\n{block}" if cleaned.strip() else block
                tomllib.loads(updated)
                mcp_config_path.parent.mkdir(parents=True, exist_ok=True)
                mcp_config_path.write_text(updated, encoding="utf-8")

    return {
        "status": "dry_run" if dry_run else "installed",
        "harness": normalized,
        "server_name": server_name,
        "skill_path": str(skill_path),
        "mcp_config_path": str(mcp_config_path) if mcp_config_path is not None else None,
        "mcp_snippet": mcp_snippet,
    }


def uninstall_harness(
    harness: str,
    *,
    server_name: str = "maglocal",
    home: Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Remove magnitude-subagent skill and MCP config entry for a supported harness."""
    base_home = _resolve_home(home)
    profile = get_harness_profile(harness, home=base_home)
    normalized = profile.name

    skill_dir = profile.skill_roots[0] / "magnitude-subagent"
    skill_removed = skill_dir.exists()
    if skill_removed and not dry_run:
        shutil.rmtree(skill_dir)

    mcp_config_path = profile.mcp_config_paths[0] if profile.mcp_config_paths else None
    mcp_removed = False

    if mcp_config_path is not None and mcp_config_path.is_file():
        if normalized in _JSON_MCP_HARNESSES:
            data = _load_json_dict(mcp_config_path)
            servers = data.get("mcpServers")
            if isinstance(servers, dict) and server_name in servers:
                mcp_removed = True
                if not dry_run:
                    _backup_file(mcp_config_path)
                    del servers[server_name]
                    _write_json_dict(mcp_config_path, data)
        elif normalized == "opencode":
            data = _load_json_dict(mcp_config_path)
            servers = data.get("mcp")
            if isinstance(servers, dict) and server_name in servers:
                mcp_removed = True
                if not dry_run:
                    _backup_file(mcp_config_path)
                    del servers[server_name]
                    _write_json_dict(mcp_config_path, data)
        elif normalized == "codex":
            existing = mcp_config_path.read_text(encoding="utf-8-sig")
            cleaned, mcp_removed = _remove_codex_server_section(existing, server_name)
            if mcp_removed and not dry_run:
                _backup_file(mcp_config_path)
                mcp_config_path.write_text(cleaned, encoding="utf-8")

    return {
        "status": "dry_run" if dry_run else "uninstalled",
        "harness": normalized,
        "server_name": server_name,
        "skill_path": str(skill_dir),
        "skill_removed": skill_removed,
        "mcp_config_path": str(mcp_config_path) if mcp_config_path is not None else None,
        "mcp_removed": mcp_removed,
    }


def run_doctor(
    *,
    home: Path | None = None,
    base_url: str | None = None,
    check_magnitude: bool = True,
) -> dict[str, Any]:
    """Run local diagnostic checks for magnitude-subagent."""
    import asyncio
    import importlib.util

    from magnitude_subagent.harness_profiles import get_active_harness_profile
    from magnitude_subagent.magnitude_client import MagnitudeClient, MagnitudeError

    sdk_installed = importlib.util.find_spec("google.antigravity") is not None
    ui_html = Path(__file__).resolve().parent / "ui" / "chat.html"
    ui_present = ui_html.is_file() and ui_html.stat().st_size > 0
    harnesses = detect_harnesses(home=home)

    active_harness: str | None = None
    harness_error: str | None = None
    try:
        active_harness = get_active_harness_profile(home=home).name
    except ValueError as exc:
        harness_error = str(exc)

    magnitude_info: dict[str, Any] = {"checked": False}
    healthy = sdk_installed and harness_error is None
    if check_magnitude:
        magnitude_info["checked"] = True
        try:
            client = MagnitudeClient(base_url=base_url)
            st = asyncio.run(client.get_status())
            magnitude_info.update(
                {
                    "reachable": True,
                    "base_url": st.get("base_url"),
                    "active_models": st.get("active_models", []),
                    "default_model": st.get("default_model"),
                }
            )
            if not st.get("active_models"):
                healthy = False
        except MagnitudeError as exc:
            magnitude_info.update({"reachable": False, "error": exc.code, "detail": exc.detail})
            healthy = False

    return {
        "status": "ok" if healthy else "degraded",
        "python": sys.version.split()[0],
        "sdk_installed": sdk_installed,
        "ui_bundled": ui_present,
        "active_harness": active_harness,
        "harness_error": harness_error,
        "harnesses": harnesses,
        "magnitude": magnitude_info,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="magnitude-subagent",
        description="Manage magnitude-subagent MCP server and skill installations across AI harnesses.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    harnesses_p = subparsers.add_parser(
        "harnesses",
        help="List supported harnesses and detection status.",
    )
    harnesses_p.add_argument("--json", action="store_true", help="Output JSON.")
    harnesses_p.add_argument("--home", type=Path, default=None, help="Override user home directory.")

    install_p = subparsers.add_parser(
        "install",
        help="Install skill and MCP server entry for a harness.",
    )
    install_p.add_argument("harness", choices=SUPPORTED_HARNESSES, type=lambda s: s.strip().lower())
    install_p.add_argument("--server-name", default="maglocal", help="MCP server key name.")
    install_p.add_argument("--base-url", default=DEFAULT_BASE_URL, help="Magnitude inference base URL.")
    install_p.add_argument("--server-dir", type=Path, default=None, help="Override server directory.")
    install_p.add_argument("--dry-run", action="store_true", help="Preview without modifying files.")
    install_p.add_argument("--home", type=Path, default=None, help="Override user home directory.")
    install_p.add_argument("--json", action="store_true", help="Output JSON.")

    uninstall_p = subparsers.add_parser(
        "uninstall",
        help="Uninstall skill and MCP server entry for a harness.",
    )
    uninstall_p.add_argument("harness", choices=SUPPORTED_HARNESSES, type=lambda s: s.strip().lower())
    uninstall_p.add_argument("--server-name", default="maglocal", help="MCP server key name.")
    uninstall_p.add_argument("--dry-run", action="store_true", help="Preview without modifying files.")
    uninstall_p.add_argument("--home", type=Path, default=None, help="Override user home directory.")
    uninstall_p.add_argument("--json", action="store_true", help="Output JSON.")

    doctor_p = subparsers.add_parser(
        "doctor",
        help="Verify SDK, harnesses, UI bundle, and live Magnitude connectivity.",
    )
    doctor_p.add_argument("--base-url", default=None, help="Override Magnitude inference base URL.")
    doctor_p.add_argument("--home", type=Path, default=None, help="Override user home directory.")
    doctor_p.add_argument("--offline", action="store_true", help="Skip live Magnitude HTTP check.")
    doctor_p.add_argument("--json", action="store_true", help="Output JSON.")

    return parser


def cli_main(argv: list[str]) -> int:
    """CLI entrypoint for harness detection, installation, and uninstallation."""
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "harnesses":
            entries = detect_harnesses(home=args.home)
            if args.json:
                print(json.dumps(entries, indent=2))
            else:
                for entry in entries:
                    flag = "detected" if entry["detected"] else "not detected"
                    mcp_str = entry["mcp_config"] or "(manual snippet)"
                    print(f"{entry['name']:<12} [{flag:<12}] skill={entry['skill_dir']} mcp={mcp_str}")
            return 0

        if args.command == "install":
            result = install_harness(
                args.harness,
                server_name=args.server_name,
                base_url=args.base_url,
                home=args.home,
                server_dir=args.server_dir,
                dry_run=args.dry_run,
            )
            if args.json:
                print(json.dumps(result, indent=2))
            else:
                print(f"[{result['status']}] {result['harness']} -> skill: {result['skill_path']}")
                if result["mcp_config_path"]:
                    print(f"MCP config: {result['mcp_config_path']} (server '{result['server_name']}')")
                else:
                    print("MCP snippet (paste into your client's MCP config):")
                    print(json.dumps(result["mcp_snippet"], indent=2))
            return 0

        if args.command == "uninstall":
            result = uninstall_harness(
                args.harness,
                server_name=args.server_name,
                home=args.home,
                dry_run=args.dry_run,
            )
            if args.json:
                print(json.dumps(result, indent=2))
            else:
                print(
                    f"[{result['status']}] {result['harness']} "
                    f"(skill_removed={result['skill_removed']}, mcp_removed={result['mcp_removed']})"
                )
            return 0

        if args.command == "doctor":
            report = run_doctor(
                home=args.home,
                base_url=args.base_url,
                check_magnitude=not args.offline,
            )
            if args.json:
                print(json.dumps(report, indent=2))
            else:
                print(f"Status:       {report['status']}")
                print(f"Python:       {report['python']}")
                print(f"SDK ready:    {report['sdk_installed']}")
                print(f"UI bundled:   {report['ui_bundled']}")
                print(f"Harness:      {report['active_harness'] or report['harness_error']}")
                mag = report["magnitude"]
                if mag.get("checked"):
                    if mag.get("reachable"):
                        print(f"Magnitude:    reachable ({mag.get('base_url')}) active={len(mag.get('active_models', []))}")
                    else:
                        print(f"Magnitude:    ERROR {mag.get('error')} ({mag.get('detail')})")
            return 0 if report["status"] == "ok" else 1
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    return 1
