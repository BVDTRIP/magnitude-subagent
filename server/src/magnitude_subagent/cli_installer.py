"""Multi-harness CLI installer and uninstaller for magnitude-subagent."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import stat
import sys
import tomllib
from pathlib import Path
from typing import Any

from magnitude_subagent.harness_profiles import SUPPORTED_HARNESSES, get_harness_profile

DEFAULT_BASE_URL = "http://127.0.0.1:10100/inference/v1"
_OWNERSHIP_FILE = ".magnitude-subagent-install.json"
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


def _plain_file_path(path: Path, home: Path) -> bool:
    """Check that the leaf and its parents inside home are ordinary paths."""
    for candidate in (path, *path.parents):
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            pass
        except NotADirectoryError:
            return False
        else:
            reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            if reparse or stat.S_ISLNK(info.st_mode):
                return False
            if candidate == path:
                if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
                    return False
            elif not stat.S_ISDIR(info.st_mode):
                return False
        if candidate == home:
            break
    return True


def _read_bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _apply_install_changes(changes: list[tuple[Path, bytes | None, bytes | None]]) -> None:
    attempted: list[tuple[Path, bytes | None]] = []
    try:
        for path, previous, updated in changes:
            if _read_bytes(path) != previous:
                raise ValueError(f"Installation target '{path}' changed during the operation.")
            attempted.append((path, previous))
            if updated is None:
                path.unlink()
            else:
                path.write_bytes(updated)
    except (OSError, ValueError) as exc:
        for path, previous in reversed(attempted):
            try:
                if _read_bytes(path) == previous:
                    continue
                if previous is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_bytes(previous)
            except OSError as rollback_error:
                exc.add_note(f"Could not restore '{path}': {rollback_error}")
        raise


def _backup_config(path: Path, content: bytes | None) -> None:
    if content is None:
        return
    try:
        with path.with_name(path.name + ".bak").open("xb") as backup:
            backup.write(content)
    except FileExistsError:
        pass


def _hash(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _json_bytes(data: dict[str, Any]) -> bytes:
    return (json.dumps(data, indent=2, allow_nan=False) + "\n").encode("utf-8")


def _hash_entry(entry: Any) -> str:
    return _hash(json.dumps(entry, sort_keys=True, allow_nan=False).encode("utf-8"))


def _entry_matches(entry: Any, expected_hash: str | None) -> bool:
    if expected_hash is None:
        return False
    try:
        return _hash_entry(entry) == expected_hash
    except (TypeError, ValueError):
        return False


def _unique_json_object(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"Duplicate config key {key!r}.")
        result[key] = value
    return result


def _load_object(content: bytes | None, path: Path, *, toml: bool = False) -> dict[str, Any]:
    text = content.decode("utf-8-sig") if content is not None else ""
    if not text.strip():
        return {}
    data = (
        tomllib.loads(text)
        if toml
        else json.loads(text, object_pairs_hook=_unique_json_object)
    )
    if not isinstance(data, dict):
        raise ValueError(f"Expected top-level object in '{path}'.")
    return data


def _load_ownership(path: Path) -> dict[str, Any]:
    content = _read_bytes(path)
    if content is None:
        return {"version": 1, "skill": {}, "mcp": {}}
    ownership = _load_object(content, path)
    if (
        ownership.get("version") != 1
        or not isinstance(ownership.get("skill"), dict)
        or not isinstance(ownership.get("mcp"), dict)
        or any(not isinstance(value, str) for value in ownership["mcp"].values())
    ):
        raise ValueError(f"Invalid installer ownership record '{path}'.")
    return ownership


def _mcp_key(harness: str) -> str:
    if harness == "codex":
        return "mcp_servers"
    if harness == "opencode":
        return "mcp"
    return "mcpServers"


def _mcp_config(
    path: Path, harness: str,
) -> tuple[bytes | None, dict[str, Any], dict[str, Any]]:
    content = _read_bytes(path)
    data = _load_object(content, path, toml=harness == "codex")
    key = _mcp_key(harness)
    servers = data.get(key, {})
    if not isinstance(servers, dict):
        raise ValueError(f"Expected an object for '{key}' in '{path}'.")
    return content, data, servers


def _toml_key(key: str) -> str:
    return key if _BARE_TOML_KEY_RE.fullmatch(key) else json.dumps(key, ensure_ascii=False)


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


def _edit_codex_config(
    content: bytes | None,
    data: dict[str, Any],
    server_name: str,
    previous_entry: dict[str, Any] | None,
    new_block: str = "",
) -> bytes:
    """Replace the exact generated TOML block while preserving adjacent config bytes."""
    original = content if content is not None else b""
    if previous_entry is not None:
        old_block = _render_codex_server_block(server_name, previous_entry["args"], previous_entry["env"])
        old_bytes = old_block.encode("utf-8")
        if original.count(old_bytes) != 1:
            raise ValueError(f"Cannot locate the exact managed TOML block for '{server_name}'.")
        updated = original.replace(old_bytes, new_block.encode("utf-8"), 1)
    else:
        separator = b"" if not original or original.endswith(b"\n") else b"\n"
        updated = original + separator + new_block.encode("utf-8")

    actual = tomllib.loads(updated.decode("utf-8-sig"))
    expected = dict(data)
    if not expected.get("mcp_servers"):
        expected.pop("mcp_servers", None)
        if not actual.get("mcp_servers"):
            actual.pop("mcp_servers", None)
    if actual != expected:
        raise ValueError(f"Editing '{server_name}' would change adjacent TOML settings.")
    return updated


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

    ownership_path = skill_path.with_name(_OWNERSHIP_FILE)
    for path in (skill_path, ownership_path, mcp_config_path):
        if path is not None and not _plain_file_path(path, base_home):
            raise ValueError(f"Unsafe installation path '{path}'.")

    previous_ownership = _read_bytes(ownership_path)
    ownership = _load_ownership(ownership_path)
    current_skill = _read_bytes(skill_path)
    if current_skill is not None and _hash(current_skill) != ownership["skill"].get("sha256"):
        raise ValueError(f"Existing '{skill_path}' is unmanaged or has changed.")

    skill = _render_skill_md(normalized, server_name, base_url).encode("utf-8")
    ownership["skill"] = {"server_name": server_name, "sha256": _hash(skill)}
    if mcp_config_path is not None:
        config_content, data, servers = _mcp_config(mcp_config_path, normalized)
        current_entry = servers.get(server_name)
        if (
            server_name in servers
            and not _entry_matches(current_entry, ownership["mcp"].get(server_name))
        ):
            raise ValueError(f"MCP server '{server_name}' is unmanaged or has changed.")
        key = _mcp_key(normalized)
        entry = mcp_snippet[key][server_name]
        servers[server_name] = entry
        data[key] = servers
        if normalized == "codex":
            config = _edit_codex_config(
                config_content, data, server_name, current_entry,
                _render_codex_server_block(server_name, args, env),
            )
        else:
            config = _json_bytes(data)
        ownership["mcp"][server_name] = _hash_entry(entry)

    if not dry_run:
        if mcp_config_path is not None:
            _backup_config(mcp_config_path, config_content)
        skill_path.parent.mkdir(parents=True, exist_ok=True)
        changes = [(skill_path, current_skill, skill)]
        if mcp_config_path is not None:
            mcp_config_path.parent.mkdir(parents=True, exist_ok=True)
            changes.append((mcp_config_path, config_content, config))
        changes.append((ownership_path, previous_ownership, _json_bytes(ownership)))
        _apply_install_changes(changes)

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
    skill_path = skill_dir / "SKILL.md"
    ownership_path = skill_dir / _OWNERSHIP_FILE
    mcp_config_path = profile.mcp_config_paths[0] if profile.mcp_config_paths else None
    skill_removed = False
    mcp_removed = False

    if _plain_file_path(ownership_path, base_home):
        previous_ownership = _read_bytes(ownership_path)
        ownership = _load_ownership(ownership_path)
        skill_owner = ownership["skill"]
        if skill_owner.get("server_name") == server_name and _plain_file_path(skill_path, base_home):
            current_skill = _read_bytes(skill_path)
            skill_removed = current_skill is not None and _hash(current_skill) == skill_owner.get("sha256")

        expected_hash = ownership["mcp"].get(server_name)
        if (
            expected_hash is not None
            and mcp_config_path is not None
            and _plain_file_path(mcp_config_path, base_home)
        ):
            try:
                config_content, data, servers = _mcp_config(mcp_config_path, normalized)
                if server_name in servers and _entry_matches(servers[server_name], expected_hash):
                    current_entry = servers.pop(server_name)
                    if normalized == "codex":
                        config = _edit_codex_config(config_content, data, server_name, current_entry)
                    else:
                        config = _json_bytes(data)
                    mcp_removed = True
            except ValueError:
                # The edited config cannot be safely rewritten. Handle the skill independently.
                pass

        if not dry_run and (mcp_removed or skill_removed):
            changes = []
            if mcp_removed and mcp_config_path is not None:
                _backup_config(mcp_config_path, config_content)
                changes.append((mcp_config_path, config_content, config))
                del ownership["mcp"][server_name]
            if skill_removed:
                changes.append((skill_path, current_skill, None))
                ownership["skill"] = {}
            has_managed_files = bool(ownership["skill"] or ownership["mcp"])
            next_ownership = _json_bytes(ownership) if has_managed_files else None
            changes.append((ownership_path, previous_ownership, next_ownership))
            _apply_install_changes(changes)
            if not has_managed_files and not any(skill_dir.iterdir()):
                skill_dir.rmdir()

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
