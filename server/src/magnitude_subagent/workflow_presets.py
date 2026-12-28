"""SQLite-backed declarative workflow presets over existing subagent runtimes."""

from __future__ import annotations

from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

from .db import connect_db

VALID_ENGINES = ("agent", "deepagents", "mcp_agent")
VALID_MODES = ("coding", "readonly", "chat")

BUILTIN_AGENTIC_PEV_ID = "preset-builtin-agentic-pev"
BUILTIN_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "id": BUILTIN_AGENTIC_PEV_ID,
        "name": "Agentic Plan, Execute & Verify",
        "engine": "agent",
        "mode": "coding",
        "persona_id": None,
        "max_model_calls": 40,
        "prompt_template": (
            "Follow this structured Plan, Execute & Verify workflow for the task below.\n\n"
            "1. Plan: Inspect relevant files and decompose the task into concrete steps, interfaces, "
            "and acceptance criteria.\n"
            "2. Discover Capabilities: Identify applicable workspace skills and MCP tools before editing.\n"
            "3. Delegate by Role: When subagents are enabled, delegate architecture/planning to `architect`, "
            "minimal workspace edits to `coder`, and independent gap/regression verification to `verifier`.\n"
            "4. Verify with Evidence: Run targeted tests or checks and report only directly observed results.\n\n"
            "Task:\n{prompt}"
        ),
    },
)


class WorkflowPresetStore:
    """Persist bounded declarative workflow presets alongside the session store."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._init_schema()

    def _init_schema(self) -> None:
        with closing(connect_db(self.path)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS workflow_presets (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    engine TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    persona_id TEXT,
                    prompt_template TEXT NOT NULL,
                    max_model_calls INTEGER NOT NULL
                )
            """)

    @contextmanager
    def _connect(self):
        with closing(connect_db(self.path)) as db, db:
            yield db

    def list(self) -> list[dict]:
        with self._connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT id, name, engine, mode, persona_id, prompt_template, max_model_calls "
                    "FROM workflow_presets ORDER BY name, id"
                )
            ]

    def get(self, preset_id: str) -> dict | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT id, name, engine, mode, persona_id, prompt_template, max_model_calls "
                "FROM workflow_presets WHERE id = ?",
                (preset_id,),
            ).fetchone()
            return dict(row) if row is not None else None

    def save(
        self,
        name: str,
        engine: str,
        mode: str,
        prompt_template: str,
        persona_id: str | None = None,
        max_model_calls: int = 20,
        preset_id: str | None = None,
    ) -> dict:
        name = (name or "").strip()
        prompt_template = (prompt_template or "").strip()
        persona_id = (persona_id or "").strip() or None
        if not 1 <= len(name) <= 100 or not 1 <= len(prompt_template) <= 16000:
            raise ValueError("Provide a name of 1–100 characters and prompt_template of 1–16000 characters.")
        if engine not in VALID_ENGINES:
            raise ValueError(f"engine must be one of {VALID_ENGINES}.")
        if mode not in VALID_MODES:
            raise ValueError(f"mode must be one of {VALID_MODES}.")
        if persona_id and len(persona_id) > 100:
            raise ValueError("persona_id must be at most 100 characters.")
        if isinstance(max_model_calls, bool) or not isinstance(max_model_calls, int) or not 1 <= max_model_calls <= 100:
            raise ValueError("max_model_calls must be an integer between 1 and 100.")

        with self._connect() as db:
            if preset_id is None:
                preset_id = f"preset-{uuid4().hex}"
                db.execute(
                    "INSERT INTO workflow_presets "
                    "(id, name, engine, mode, persona_id, prompt_template, max_model_calls) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (preset_id, name, engine, mode, persona_id, prompt_template, max_model_calls),
                )
            else:
                changed = db.execute(
                    "UPDATE workflow_presets "
                    "SET name = ?, engine = ?, mode = ?, persona_id = ?, prompt_template = ?, max_model_calls = ? "
                    "WHERE id = ?",
                    (name, engine, mode, persona_id, prompt_template, max_model_calls, preset_id),
                )
                if changed.rowcount == 0:
                    raise KeyError(preset_id)
        return {
            "id": preset_id,
            "name": name,
            "engine": engine,
            "mode": mode,
            "persona_id": persona_id,
            "prompt_template": prompt_template,
            "max_model_calls": max_model_calls,
        }

    def delete(self, preset_id: str) -> bool:
        with self._connect() as db:
            return db.execute("DELETE FROM workflow_presets WHERE id = ?", (preset_id,)).rowcount == 1

    def seed_builtin_presets(self) -> int:
        """Idempotently insert built-in workflow presets without modifying user presets."""
        inserted = 0
        with self._connect() as db:
            for preset in BUILTIN_PRESETS:
                cur = db.execute(
                    "INSERT OR IGNORE INTO workflow_presets "
                    "(id, name, engine, mode, persona_id, prompt_template, max_model_calls) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        preset["id"],
                        preset["name"],
                        preset["engine"],
                        preset["mode"],
                        preset["persona_id"],
                        preset["prompt_template"],
                        preset["max_model_calls"],
                    ),
                )
                inserted += cur.rowcount
        return inserted
