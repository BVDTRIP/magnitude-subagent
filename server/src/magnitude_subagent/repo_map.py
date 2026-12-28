"""Pure-Python repository map builder with import-graph ranking and TTL caching."""

from __future__ import annotations

import os
import posixpath
import re
import threading
import time
from pathlib import Path
from typing import Any

SOURCE_EXTENSIONS: frozenset[str] = frozenset({
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".mjs",
    ".rs",
})

SKIP_DIRS: frozenset[str] = frozenset({
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "dist",
    "build",
    "target",
    "__pycache__",
    ".pytest_cache",
})

MAX_FILE_READ_BYTES = 512 * 1024
_MAX_CACHE_ENTRIES = 64
_GENERIC_STEMS = frozenset({"__init__", "index", "mod", "lib", "main"})

_PY_FROM_RE = re.compile(r"^\s*from\s+(\.+[A-Za-z0-9_.]*|[A-Za-z0-9_.]+)\s+import\s+([^\n#]+)", re.MULTILINE)
_PY_IMPORT_RE = re.compile(r"^\s*import\s+([^\n#]+)", re.MULTILINE)
_JS_FROM_RE = re.compile(
    r"""^\s*(?:import|export)\s+(?:(?:[^\n'";{]{0,80}\{[^'";}]{0,400}\}|[^\n'";]{0,200}?)\s+from\s+)?['"]([^'"]+)['"]""",
    re.MULTILINE,
)
_JS_CALL_IMPORT_RE = re.compile(r"""(?:require|import)\(\s*['"]([^'"]+)['"]\s*\)""")
_RUST_MOD_RE = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?mod\s+([A-Za-z0-9_]+)\s*;", re.MULTILINE)
_RUST_USE_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?use\s+(crate|super|self)::([A-Za-z0-9_:]+)",
    re.MULTILINE,
)

_SNIPPET_DEF_RE = re.compile(
    r"^\s*(?:async\s+def|def|class|export\s+(?:default\s+)?(?:async\s+)?(?:function|class|const|interface|type)|"
    r"function|pub\s+(?:async\s+)?(?:fn|struct|enum|trait)|fn|struct|enum|trait|impl)\b"
)
_QUERY_TOKEN_RE = re.compile(r"[a-z0-9_]+")

_CACHE_LOCK = threading.Lock()
_CACHE: dict[tuple[str, str, int, int], tuple[float, dict[str, Any]]] = {}


def _validate_workspace(workspace: str) -> Path:
    if not isinstance(workspace, str) or not workspace.strip():
        raise ValueError("An absolute workspace directory is required.")
    path = Path(workspace)
    if not path.is_absolute():
        raise ValueError("An absolute workspace directory is required.")
    try:
        resolved = path.resolve(strict=True)
        if not resolved.is_dir():
            raise ValueError("The workspace must be an existing directory.")
    except (OSError, RuntimeError) as exc:
        raise ValueError("The workspace must be a resolvable directory.") from exc
    return resolved


def _extract_snippet(text: str, fallback: str) -> str:
    lines = [line.strip() for line in text.splitlines()]
    for line in lines:
        if line and _SNIPPET_DEF_RE.match(line):
            cleaned = re.sub(r"\s+", " ", line)
            return cleaned[:137] + "..." if len(cleaned) > 140 else cleaned
    for line in lines:
        if line and not line.startswith(("#", "//", "/*", "*")):
            cleaned = re.sub(r"\s+", " ", line)
            return cleaned[:137] + "..." if len(cleaned) > 140 else cleaned
    return fallback


def _extract_raw_imports(ext: str, text: str) -> list[tuple[str, str]]:
    """Return `(kind, target)` tuples extracted from source text."""
    targets: list[tuple[str, str]] = []
    if ext == ".py":
        for match in _PY_FROM_RE.finditer(text):
            mod = match.group(1).strip()
            imported = match.group(2).strip()
            targets.append(("py", mod))
            if mod.endswith("."):
                for part in imported.split(","):
                    name = part.strip().split(" as ")[0].strip()
                    if name and name != "*" and re.fullmatch(r"[A-Za-z0-9_]+", name):
                        targets.append(("py", f"{mod}{name}"))
        for match in _PY_IMPORT_RE.finditer(text):
            for part in match.group(1).split(","):
                mod = part.strip().split(" as ")[0].strip()
                if mod:
                    targets.append(("py", mod))
    elif ext in {".ts", ".tsx", ".js", ".jsx", ".mjs"}:
        for match in _JS_FROM_RE.finditer(text):
            targets.append(("js", match.group(1).strip()))
        for match in _JS_CALL_IMPORT_RE.finditer(text):
            targets.append(("js", match.group(1).strip()))
    elif ext == ".rs":
        for match in _RUST_MOD_RE.finditer(text):
            targets.append(("rs_mod", match.group(1).strip()))
        for match in _RUST_USE_RE.finditer(text):
            scope = match.group(1)
            path_part = match.group(2).strip(":")
            targets.append((f"rs_{scope}", path_part))
    return targets


def _resolve_import_targets(
    src_rel: str,
    kind: str,
    target: str,
    path_set: set[str],
    stem_map: dict[str, list[str]],
) -> list[str]:
    src_dir = posixpath.dirname(src_rel)
    candidates: list[str] = []

    if kind == "py":
        if target.startswith("."):
            dots = len(target) - len(target.lstrip("."))
            rem = target[dots:]
            base = src_dir
            for _ in range(dots - 1):
                base = posixpath.dirname(base)
            rel_mod = rem.replace(".", "/") if rem else ""
            joined = posixpath.normpath(posixpath.join(base, rel_mod)) if rel_mod else base
            if joined == ".":
                joined = ""
            if joined:
                candidates.extend((f"{joined}.py", f"{joined}/__init__.py"))
        else:
            mod_path = target.replace(".", "/")
            candidates.extend((
                f"{mod_path}.py",
                f"{mod_path}/__init__.py",
                f"src/{mod_path}.py",
                f"src/{mod_path}/__init__.py",
            ))
            if src_dir:
                candidates.extend((
                    posixpath.normpath(posixpath.join(src_dir, f"{mod_path}.py")),
                    posixpath.normpath(posixpath.join(src_dir, f"{mod_path}/__init__.py")),
                ))
            parts = target.split(".")
            for idx in range(1, len(parts)):
                sub = "/".join(parts[idx:])
                candidates.extend((f"{sub}.py", f"{sub}/__init__.py"))
            leaf = parts[-1]
            if leaf not in _GENERIC_STEMS:
                for matched in stem_map.get(leaf, []):
                    if matched.endswith(".py"):
                        candidates.append(matched)

    elif kind == "js":
        if target.startswith("."):
            joined = posixpath.normpath(posixpath.join(src_dir, target))
            candidates.append(joined)
            for suffix in (".ts", ".tsx", ".js", ".jsx", ".mjs"):
                candidates.append(f"{joined}{suffix}")
                candidates.append(f"{joined}/index{suffix}")
        else:
            cleaned = target.removeprefix("@/")
            candidates.append(cleaned)
            for suffix in (".ts", ".tsx", ".js", ".jsx", ".mjs"):
                candidates.append(f"{cleaned}{suffix}")
                candidates.append(f"src/{cleaned}{suffix}")
                candidates.append(f"{cleaned}/index{suffix}")

    elif kind == "rs_mod":
        base = posixpath.join(src_dir, target) if src_dir else target
        candidates.extend((f"{base}.rs", f"{base}/mod.rs"))

    elif kind in {"rs_crate", "rs_super", "rs_self"}:
        segs = [s for s in target.split("::") if s]
        base = src_dir if kind == "rs_self" else (posixpath.dirname(src_dir) if kind == "rs_super" else "")
        for end in range(len(segs), 0, -1):
            sub = "/".join(segs[:end])
            if kind == "rs_crate":
                candidates.extend((
                    f"src/{sub}.rs",
                    f"src/{sub}/mod.rs",
                    f"{sub}.rs",
                    f"{sub}/mod.rs",
                ))
            else:
                joined = posixpath.normpath(posixpath.join(base, sub)) if base else sub
                candidates.extend((f"{joined}.rs", f"{joined}/mod.rs"))

    return [c for c in dict.fromkeys(candidates) if c in path_set and c != src_rel]


def _copy_result(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "workspace": result["workspace"],
        "files": [dict(item) for item in result["files"]],
        "count": result["count"],
    }


def build_repo_map(
    workspace: str,
    *,
    query: str | None = None,
    limit: int = 20,
    max_files: int = 2000,
    ttl_seconds: float = 60.0,
) -> dict[str, Any]:
    """Walk `workspace`, rank source files by inbound imports and query terms, and cache briefly."""
    resolved = _validate_workspace(workspace)
    norm_query = (query or "").strip()
    clamped_limit = max(0, int(limit))
    clamped_max_files = max(0, int(max_files))
    cache_key = (str(resolved), norm_query, clamped_limit, clamped_max_files)

    if ttl_seconds > 0:
        now = time.monotonic()
        with _CACHE_LOCK:
            entry = _CACHE.get(cache_key)
            if entry is not None and (now - entry[0]) < ttl_seconds:
                return _copy_result(entry[1])

    file_records: list[tuple[str, str, str]] = []
    visited = 0
    for root, dirnames, filenames in os.walk(resolved, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for fname in sorted(filenames):
            if visited >= clamped_max_files:
                break
            visited += 1
            full_path = Path(root) / fname
            if full_path.is_symlink():
                continue
            ext = full_path.suffix.lower()
            if ext not in SOURCE_EXTENSIONS:
                continue
            try:
                rel_posix = full_path.relative_to(resolved).as_posix()
                with full_path.open("rb") as fh:
                    text = fh.read(MAX_FILE_READ_BYTES).decode("utf-8", errors="replace")
            except (OSError, ValueError):
                continue
            file_records.append((rel_posix, ext, text))
        if visited >= clamped_max_files:
            break

    path_set = {rel for rel, _, _ in file_records}
    stem_map: dict[str, list[str]] = {}
    for rel, _, _ in file_records:
        stem = Path(rel).stem
        stem_map.setdefault(stem, []).append(rel)

    inbound_counts: dict[str, int] = {rel: 0 for rel, _, _ in file_records}
    for rel, ext, text in file_records:
        seen_targets: set[str] = set()
        for kind, raw_target in _extract_raw_imports(ext, text):
            for resolved_target in _resolve_import_targets(rel, kind, raw_target, path_set, stem_map):
                if resolved_target not in seen_targets:
                    seen_targets.add(resolved_target)
                    inbound_counts[resolved_target] += 1

    terms = list(dict.fromkeys(_QUERY_TOKEN_RE.findall(norm_query.lower())))
    scored_files: list[dict[str, Any]] = []
    for rel, _, text in file_records:
        score = float(inbound_counts[rel])
        if terms:
            rel_lower = rel.lower()
            text_lower = text.lower()
            for term in terms:
                if term in rel_lower:
                    score += 2.0
                if term in text_lower:
                    score += 1.0
        scored_files.append({
            "path": rel,
            "score": score,
            "snippet": _extract_snippet(text, rel),
        })

    scored_files.sort(key=lambda item: (-item["score"], item["path"]))
    selected = scored_files[:clamped_limit]
    result = {
        "workspace": str(resolved),
        "files": selected,
        "count": len(selected),
    }

    if ttl_seconds > 0:
        now = time.monotonic()
        with _CACHE_LOCK:
            if len(_CACHE) >= _MAX_CACHE_ENTRIES:
                expired = [k for k, (ts, _) in _CACHE.items() if (now - ts) >= ttl_seconds]
                for k in expired:
                    _CACHE.pop(k, None)
                if len(_CACHE) >= _MAX_CACHE_ENTRIES:
                    oldest = min(_CACHE.items(), key=lambda kv: kv[1][0])[0]
                    _CACHE.pop(oldest, None)
            _CACHE[cache_key] = (now, _copy_result(result))

    return result


def render_repo_map_section(result: dict[str, Any], *, max_chars: int = 2400) -> str:
    """Render a bounded markdown-like repository map section from `build_repo_map` output."""
    files = result.get("files") if isinstance(result, dict) else None
    if not files or max_chars <= 0:
        return ""

    workspace = result.get("workspace", "")
    header = f"Repository map ({workspace}):" if workspace else "Repository map:"
    if len(header) >= max_chars:
        return header[:max_chars]

    lines = [header]
    used = len(header)
    for item in files:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path", "")).strip()
        snippet = str(item.get("snippet", "")).strip()
        if not path:
            continue
        line = f"- {path} — {snippet}" if snippet else f"- {path}"
        projected = used + 1 + len(line)
        if projected <= max_chars:
            lines.append(line)
            used = projected
            continue
        remaining = max_chars - used - 1
        if remaining >= len(f"- {path}"):
            lines.append(line[:remaining])
        break
    return "\n".join(lines)[:max_chars]
