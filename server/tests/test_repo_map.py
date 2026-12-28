"""Tests for pure-Python repository map generation and rendering."""

from __future__ import annotations

from pathlib import Path

import pytest

from magnitude_subagent import repo_map
from magnitude_subagent.repo_map import build_repo_map, render_repo_map_section


def test_build_repo_map_ranks_hub_above_leaf(tmp_path: Path) -> None:
    (tmp_path / "hub.py").write_text("def shared_helper():\n    return 42\n", encoding="utf-8")
    (tmp_path / "leaf.py").write_text("def isolated():\n    return 1\n", encoding="utf-8")
    (tmp_path / "a.py").write_text("from hub import shared_helper\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("import hub\n", encoding="utf-8")
    (tmp_path / "c.py").write_text("from .hub import shared_helper\n", encoding="utf-8")

    result = build_repo_map(str(tmp_path), ttl_seconds=0.0)
    assert result["workspace"] == str(tmp_path.resolve())
    assert result["count"] == len(result["files"]) == 5

    scores = {item["path"]: item["score"] for item in result["files"]}
    assert scores["hub.py"] > scores["leaf.py"]
    paths = [item["path"] for item in result["files"]]
    assert paths[0] == "hub.py"
    assert all(isinstance(item["snippet"], str) and item["snippet"] for item in result["files"])


def test_build_repo_map_supports_ts_js_rust_and_query_boost(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "utils.ts").write_text("export function formatName() { return 'x'; }\n", encoding="utf-8")
    (src / "app.ts").write_text("import { formatName } from './utils';\n", encoding="utf-8")
    (src / "index.jsx").write_text("const u = require('./utils');\n", encoding="utf-8")
    (src / "core.rs").write_text("pub fn run() {}\n", encoding="utf-8")
    (src / "lib.rs").write_text("mod core;\nuse crate::core::run;\n", encoding="utf-8")
    (src / "auth_token.py").write_text("def verify_token():\n    pass\n", encoding="utf-8")

    res = build_repo_map(str(tmp_path), query="auth_token", ttl_seconds=0.0)
    paths = [item["path"] for item in res["files"]]
    assert "src/utils.ts" in paths
    assert "src/core.rs" in paths
    assert paths[0] == "src/auth_token.py"


def test_build_repo_map_skips_ignored_dirs_and_respects_caps(tmp_path: Path) -> None:
    (tmp_path / "hub.py").write_text("def core():\n    pass\n", encoding="utf-8")
    (tmp_path / "leaf.py").write_text("x = 1\n", encoding="utf-8")

    for ignored in (
        ".git",
        "node_modules",
        ".venv",
        "venv",
        "dist",
        "build",
        "target",
        "__pycache__",
        ".pytest_cache",
    ):
        d = tmp_path / ignored
        d.mkdir()
        (d / "noise.py").write_text("import hub\n", encoding="utf-8")

    res = build_repo_map(str(tmp_path), ttl_seconds=0.0)
    paths = {item["path"] for item in res["files"]}
    assert paths == {"hub.py", "leaf.py"}
    scores = {item["path"]: item["score"] for item in res["files"]}
    assert scores["hub.py"] == scores["leaf.py"]

    # Large file > 512 KiB is truncated safely and max_files caps traversal.
    (tmp_path / "big.py").write_text("# " + ("x" * (600 * 1024)) + "\n", encoding="utf-8")
    capped = build_repo_map(str(tmp_path), max_files=2, ttl_seconds=0.0)
    assert capped["count"] == 2


def test_build_repo_map_rejects_relative_and_missing_workspace(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        build_repo_map("relative/workspace")

    with pytest.raises(ValueError):
        build_repo_map(str(tmp_path / "missing-dir"))

    file_path = tmp_path / "file.txt"
    file_path.write_text("hello", encoding="utf-8")
    with pytest.raises(ValueError):
        build_repo_map(str(file_path))


def test_render_repo_map_section_bounds_and_empty() -> None:
    assert render_repo_map_section({"workspace": "/tmp", "files": [], "count": 0}) == ""

    sample = {
        "workspace": "/repo",
        "files": [
            {"path": f"pkg/module_{i}.py", "score": 10.0 - i, "snippet": "def handler(): pass"}
            for i in range(15)
        ],
        "count": 15,
    }
    rendered = render_repo_map_section(sample, max_chars=180)
    assert rendered
    assert len(rendered) <= 180
    assert "- pkg/module_0.py — " in rendered

    tiny = render_repo_map_section(sample, max_chars=20)
    assert len(tiny) <= 20
    assert render_repo_map_section(sample, max_chars=0) == ""


def test_build_repo_map_ttl_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1000.0]
    monkeypatch.setattr(repo_map.time, "monotonic", lambda: now[0])

    (tmp_path / "first.py").write_text("def a():\n    pass\n", encoding="utf-8")
    first = build_repo_map(str(tmp_path), ttl_seconds=60.0)
    assert [f["path"] for f in first["files"]] == ["first.py"]

    (tmp_path / "second.py").write_text("def b():\n    pass\n", encoding="utf-8")
    cached = build_repo_map(str(tmp_path), ttl_seconds=60.0)
    assert [f["path"] for f in cached["files"]] == ["first.py"]

    now[0] += 61.0
    refreshed = build_repo_map(str(tmp_path), ttl_seconds=60.0)
    assert [f["path"] for f in refreshed["files"]] == ["first.py", "second.py"]
