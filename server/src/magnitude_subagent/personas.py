import math
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Literal
from uuid import uuid4

from .db import connect_db


PERSONAS: dict[str, tuple[str, str]] = {
    "explainer": (
        "Explainer",
        "Explain concepts using concrete examples. Define domain terms when they first matter.",
    ),
    "reviewer": (
        "Reviewer",
        "Prioritize verifiable findings, explain their impact, and identify missing evidence.",
    ),
}


def _validate_sampling_hint(
    value: float | None, name: str, *, low: float, high: float, allow_low: bool = True
) -> float | None:
    """Validate optional persona sampling bounds before persisting."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number.")
    num = float(value)
    if (num < low if allow_low else num <= low) or num > high:
        op = "<=" if allow_low else "<"
        raise ValueError(f"{name} must satisfy {low} {op} {name} <= {high}.")
    return num


class PersonaStore:
    """Persist custom profiles alongside the owning session store."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._init_schema()

    def _init_schema(self) -> None:
        with closing(connect_db(self.path)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS personas (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    instructions TEXT NOT NULL,
                    model TEXT,
                    temperature REAL,
                    top_p REAL
                )
            """)
            cols = {row["name"] for row in db.execute("PRAGMA table_info(personas)")}
            for column in ("temperature", "top_p"):
                if column not in cols:
                    db.execute(f"ALTER TABLE personas ADD COLUMN {column} REAL")

    @contextmanager
    def _connect(self):
        with closing(connect_db(self.path)) as db, db:
            yield db

    def list(self) -> list[dict]:
        with self._connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT id, name, instructions, model, temperature, top_p FROM personas ORDER BY name, id"
            )]

    def get(self, persona_id: str) -> dict | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT id, name, instructions, model, temperature, top_p FROM personas WHERE id = ?",
                (persona_id,),
            ).fetchone()
            return dict(row) if row is not None else None

    def save(
        self,
        name: str,
        instructions: str,
        model: str | None = None,
        persona_id: str | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
    ) -> dict:
        name, instructions = name.strip(), instructions.strip()
        model = (model or "").strip() or None
        if not 1 <= len(name) <= 100 or not 1 <= len(instructions) <= 16000:
            raise ValueError("Provide a name of 1–100 characters and instructions of 1–16000 characters.")
        if model and len(model) > 500:
            raise ValueError("Model identifiers must be at most 500 characters.")
        temperature = _validate_sampling_hint(temperature, "temperature", low=0.0, high=2.0, allow_low=True)
        top_p = _validate_sampling_hint(top_p, "top_p", low=0.0, high=1.0, allow_low=False)

        with self._connect() as db:
            if persona_id is None:
                persona_id = f"custom-{uuid4().hex}"
                db.execute(
                    "INSERT INTO personas (id, name, instructions, model, temperature, top_p) VALUES (?, ?, ?, ?, ?, ?)",
                    (persona_id, name, instructions, model, temperature, top_p),
                )
            else:
                changed = db.execute(
                    "UPDATE personas SET name = ?, instructions = ?, model = ?, temperature = ?, top_p = ? WHERE id = ?",
                    (name, instructions, model, temperature, top_p, persona_id),
                )
                if changed.rowcount == 0:
                    raise KeyError(persona_id)
        return {
            "id": persona_id,
            "name": name,
            "instructions": instructions,
            "model": model,
            "temperature": temperature,
            "top_p": top_p,
        }

    def delete(self, persona_id: str) -> bool:
        with self._connect() as db:
            return db.execute("DELETE FROM personas WHERE id = ?", (persona_id,)).rowcount == 1


def resolve_persona_instructions(
    persona_store: PersonaStore,
    persona_id: str | None,
    fallback_instructions: str | None = None,
) -> tuple[str | None, Literal["live", "fallback", "none"]]:
    """Resolve live built-in or custom persona instructions, falling back to a saved snapshot."""
    if isinstance(persona_id, str) and persona_id:
        builtin = PERSONAS.get(persona_id)
        if builtin is not None:
            return builtin[1], "live"
        custom = persona_store.get(persona_id)
        if custom is not None:
            return custom["instructions"], "live"
    if fallback_instructions:
        return fallback_instructions, "fallback"
    return None, "none"
