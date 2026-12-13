"""Unit tests for ProjectMemory provenance, schema migration, and TF-IDF ranking."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from magnitude_subagent.project_memory import ProjectMemory


def test_project_memory_persists_and_updates_source_conversation_id(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    memory = ProjectMemory(tmp_path / "project-memory.sqlite3")

    plain_id = memory.save(str(workspace), "Plain note", "No conversation link.", "manual")
    linked_id = memory.save(
        str(workspace),
        "Linked note",
        "Captured from subagent session.",
        "subagent",
        source_conversation_id="  conv-alpha-1  ",
    )

    literal_rows = {row["id"]: row for row in memory.search(str(workspace), "", limit=10)}
    assert literal_rows[plain_id]["source_conversation_id"] is None
    assert literal_rows[linked_id]["source_conversation_id"] == "conv-alpha-1"

    ranked_rows = {row["id"]: row for row in memory.search(str(workspace), "subagent", limit=10, ranked=True)}
    assert ranked_rows[linked_id]["source_conversation_id"] == "conv-alpha-1"

    memory.save(
        str(workspace),
        "Linked note",
        "Updated provenance.",
        "subagent",
        memory_id=linked_id,
        source_conversation_id="conv-beta-2",
    )
    updated = {row["id"]: row for row in memory.search(str(workspace), "Updated", limit=10)}
    assert updated[linked_id]["source_conversation_id"] == "conv-beta-2"

    with pytest.raises(ValueError, match="source_conversation_id"):
        memory.save(
            str(workspace),
            "Bad provenance",
            "Too long.",
            "manual",
            source_conversation_id="x" * 501,
        )


def test_project_memory_auto_migrates_legacy_database(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    db_path = tmp_path / "project-memory.sqlite3"
    scope = ProjectMemory.scope(str(workspace))

    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("""
            CREATE TABLE project_memory (
                workspace TEXT NOT NULL,
                id TEXT NOT NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                source TEXT NOT NULL,
                updated_at INTEGER NOT NULL DEFAULT (unixepoch()),
                PRIMARY KEY (workspace, id)
            )
        """)
        db.execute(
            "INSERT INTO project_memory (workspace, id, title, content, source) VALUES (?, ?, ?, ?, ?)",
            (scope, "legacy-1", "Legacy entry", "Stored before provenance existed.", "manual"),
        )
        db.commit()

    memory = ProjectMemory(db_path)
    new_id = memory.save(
        str(workspace),
        "Migrated entry",
        "Stored after provenance migration.",
        "subagent",
        source_conversation_id="conv-migrated",
    )

    rows = {row["id"]: row for row in memory.search(str(workspace), "", limit=10)}
    assert rows["legacy-1"]["source_conversation_id"] is None
    assert rows[new_id]["source_conversation_id"] == "conv-migrated"


def test_project_memory_tfidf_ranking_prefers_rare_terms_and_isolates_workspaces(tmp_path: Path) -> None:
    project = tmp_path / "project"
    other = tmp_path / "other"
    project.mkdir()
    other.mkdir()
    memory = ProjectMemory(tmp_path / "project-memory.sqlite3")

    # Rare-term memory saved first (older rowid) with rare term only in content.
    quorum_id = memory.save(str(project), "Consensus note", "Cluster requires quorum for writes.", "doc")

    # Multiple newer memories sharing the common term "config", including title + repeated hits.
    memory.save(str(project), "Config", "config config config defaults", "doc")
    memory.save(str(project), "Config guide", "Baseline config overview.", "doc")
    memory.save(str(project), "Config overrides", "Environment config flags.", "doc")

    # Unrelated workspace with many "quorum" entries must neither leak nor dilute project IDF.
    for idx in range(6):
        memory.save(str(other), f"Other quorum {idx}", "Private quorum config entry.", "doc")

    ranked = memory.search(str(project), "config quorum", limit=5, ranked=True)
    assert [row["id"] for row in ranked][0] == quorum_id
    assert all("Other quorum" not in row["title"] for row in ranked)
