import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4


class PersonaStore:
    """Persist custom profiles alongside the owning session store."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def _connect(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("""
                CREATE TABLE IF NOT EXISTS personas (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    instructions TEXT NOT NULL,
                    model TEXT
                )
            """)
            yield db

    def list(self) -> list[dict]:
        with self._connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT id, name, instructions, model FROM personas ORDER BY name, id"
            )]

    def get(self, persona_id: str) -> dict | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM personas WHERE id = ?", (persona_id,)).fetchone()
            return dict(row) if row is not None else None

    def save(self, name: str, instructions: str, model: str | None, persona_id: str | None) -> dict:
        name, instructions = name.strip(), instructions.strip()
        model = (model or "").strip() or None
        if not 1 <= len(name) <= 100 or not 1 <= len(instructions) <= 16000:
            raise ValueError("Provide a name of 1–100 characters and instructions of 1–16000 characters.")
        if model and len(model) > 500:
            raise ValueError("Model identifiers must be at most 500 characters.")

        with self._connect() as db:
            if persona_id is None:
                persona_id = f"custom-{uuid4().hex}"
                db.execute("INSERT INTO personas VALUES (?, ?, ?, ?)", (persona_id, name, instructions, model))
            else:
                changed = db.execute(
                    "UPDATE personas SET name = ?, instructions = ?, model = ? WHERE id = ?",
                    (name, instructions, model, persona_id),
                )
                if changed.rowcount == 0:
                    raise KeyError(persona_id)
        return {"id": persona_id, "name": name, "instructions": instructions, "model": model}

    def delete(self, persona_id: str) -> bool:
        with self._connect() as db:
            return db.execute("DELETE FROM personas WHERE id = ?", (persona_id,)).rowcount == 1
