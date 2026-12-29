"""Ranked cross-session transcript search with bounded excerpts (RS-08)."""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from typing import Any

MAX_QUERY_TERMS = 16
MAX_EXCERPT_CHARS = 240
DEFAULT_EXCERPT_WINDOW = 220

STOPWORDS: frozenset[str] = frozenset(
    {
        # Domain-specific noise
        "chat",
        "chats",
        # English
        "the",
        "and",
        "for",
        "that",
        "this",
        "with",
        "from",
        "are",
        "was",
        "were",
        "have",
        "has",
        "had",
        "not",
        "but",
        "what",
        "when",
        "where",
        "which",
        "who",
        "how",
        "why",
        "can",
        "could",
        "would",
        "should",
        "will",
        "about",
        "into",
        "over",
        "after",
        "before",
        "under",
        "above",
        "between",
        "through",
        "during",
        "without",
        "again",
        "further",
        "then",
        "once",
        "here",
        "there",
        "all",
        "any",
        "both",
        "each",
        "few",
        "more",
        "most",
        "other",
        "some",
        "such",
        "only",
        "own",
        "same",
        "than",
        "too",
        "very",
        "just",
        "also",
        "been",
        "being",
        "does",
        "did",
        "doing",
        "you",
        "your",
        "yours",
        "they",
        "them",
        "their",
        "our",
        "ours",
        "his",
        "her",
        "its",
        "out",
        "off",
        "now",
        "may",
        "might",
        "must",
        "shall",
        # Italian
        "che",
        "con",
        "per",
        "una",
        "uno",
        "gli",
        "dei",
        "del",
        "della",
        "delle",
        "dello",
        "degli",
        "nel",
        "nella",
        "nelle",
        "nello",
        "negli",
        "sul",
        "sulla",
        "sulle",
        "sullo",
        "sugli",
        "dal",
        "dalla",
        "dalle",
        "dallo",
        "dagli",
        "tra",
        "fra",
        "come",
        "dove",
        "quando",
        "quale",
        "quali",
        "questo",
        "questa",
        "questi",
        "queste",
        "quello",
        "quella",
        "quelli",
        "quelle",
        "sono",
        "siamo",
        "siete",
        "era",
        "erano",
        "essere",
        "stato",
        "stata",
        "stati",
        "state",
        "non",
        "piu",
        "anche",
        "molto",
        "tutto",
        "tutti",
        "tutte",
        "solo",
        "cosa",
        "cose",
        "suo",
        "sua",
        "suoi",
        "sue",
        "loro",
        "nostro",
        "vostro",
        # German
        "der",
        "die",
        "das",
        "den",
        "dem",
        "des",
        "ein",
        "eine",
        "einer",
        "einem",
        "einen",
        "eines",
        "und",
        "oder",
        "aber",
        "mit",
        "von",
        "aus",
        "bei",
        "auf",
        "fur",
        "für",
        "uber",
        "über",
        "unter",
        "vor",
        "nach",
        "zwischen",
        "durch",
        "ohne",
        "nicht",
        "auch",
        "noch",
        "nur",
        "wie",
        "wer",
        "wann",
        "warum",
        "welche",
        "welcher",
        "welches",
        "dieser",
        "diese",
        "dieses",
        "jener",
        "jene",
        "jenes",
        "sind",
        "war",
        "waren",
        "sein",
        "ist",
        "hat",
        "haben",
        "hatte",
        "hatten",
        "wird",
        "werden",
        "wurde",
        "wurden",
        "kann",
        "konnte",
        "können",
        "muss",
        "müssen",
        "soll",
        "sollen",
        "ihr",
        "ihre",
        "seine",
        "unser",
        "euer",
        "alle",
        "alles",
        "mehr",
        "sehr",
        "schon",
        "dann",
        "hier",
        "dort",
    }
)

_TOKEN_SPLIT_RE = re.compile(r"[^\w-]+")
_WHITESPACE_RE = re.compile(r"\s+")


def extract_query_terms(query: str) -> list[str]:
    """Lowercase and split query into deduplicated non-stopword terms (len > 2, max 16)."""
    if not isinstance(query, str):
        return []
    terms: list[str] = []
    seen: set[str] = set()
    for token in _TOKEN_SPLIT_RE.split(query.lower()):
        if len(token) <= 2 or token in STOPWORDS or token in seen:
            continue
        seen.add(token)
        terms.append(token)
        if len(terms) >= MAX_QUERY_TERMS:
            break
    return terms


def build_excerpt(text: str, hit_index: int, *, window: int = DEFAULT_EXCERPT_WINDOW) -> str:
    """Build a whitespace-collapsed excerpt centered ~80 chars before `hit_index`, capped at 240 chars."""
    if not isinstance(text, str) or not text:
        return ""
    effective_window = max(1, min(int(window), MAX_EXCERPT_CHARS - 2))
    clamped_hit = max(0, min(int(hit_index), len(text)))
    start = max(0, clamped_hit - 80)
    end = min(len(text), start + effective_window)
    snippet = _WHITESPACE_RE.sub(" ", text[start:end]).strip()
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    result = f"{prefix}{snippet}{suffix}"
    if len(result) > MAX_EXCERPT_CHARS:
        result = result[: MAX_EXCERPT_CHARS - 1].rstrip() + "…"
    return result


def _format_utc_date(updated_at: float) -> str:
    if not math.isfinite(updated_at) or updated_at <= 0:
        return ""
    try:
        return datetime.fromtimestamp(updated_at, tz=timezone.utc).strftime("%Y-%m-%d")
    except (OSError, OverflowError, ValueError):
        return ""


def rank_session_hits(
    query: str,
    sessions: list[dict[str, Any]],
    *,
    exclude_conversation_id: str | None = None,
    limit: int = 5,
) -> dict[str, Any]:
    """Rank cross-session transcript hits by term, title, and phrase matches with recency tie-break."""
    terms = extract_query_terms(query)
    if not terms:
        raise ValueError("query_too_vague")

    clamped_limit = max(1, min(int(limit), 10))
    phrase = _WHITESPACE_RE.sub(" ", query.strip().lower())
    candidates: list[tuple[int, float, str, dict[str, Any]]] = []

    for session in sessions:
        if not isinstance(session, dict):
            continue
        conv_id = str(session.get("conversation_id") or "")
        if not conv_id:
            continue
        if exclude_conversation_id is not None and conv_id == exclude_conversation_id:
            continue

        title = str(session.get("title") or "")
        lowered_title = title.lower()
        title_term_matches = sum(1 for term in terms if term in lowered_title)

        raw_updated = session.get("updated_at")
        updated_at = (
            float(raw_updated)
            if isinstance(raw_updated, (int, float))
            and not isinstance(raw_updated, bool)
            and math.isfinite(float(raw_updated))
            else 0.0
        )
        date_str = _format_utc_date(updated_at)

        turns = session.get("turns")
        if not isinstance(turns, list):
            continue

        best_score = 0
        best_match: dict[str, Any] | None = None

        for turn in turns:
            if not isinstance(turn, dict):
                continue
            for field_name, role in (("prompt", "user"), ("text", "assistant")):
                raw_text = turn.get(field_name)
                if not isinstance(raw_text, str) or not raw_text.strip():
                    continue
                normalized_text = _WHITESPACE_RE.sub(" ", raw_text).strip()
                lowered_text = normalized_text.lower()
                matched_terms = sum(1 for term in terms if term in lowered_text)
                if matched_terms == 0:
                    continue
                phrase_bonus = 3 if len(phrase) > 4 and phrase in lowered_text else 0
                score = matched_terms + 2 * title_term_matches + phrase_bonus
                if score > best_score:
                    if phrase_bonus:
                        hit_index = lowered_text.find(phrase)
                    else:
                        hit_index = min(lowered_text.find(term) for term in terms if term in lowered_text)
                    best_score = score
                    best_match = {
                        "conversation_id": conv_id,
                        "title": title,
                        "date": date_str,
                        "role": role,
                        "score": score,
                        "excerpt": build_excerpt(normalized_text, hit_index),
                    }

        if best_match is not None:
            candidates.append((best_score, updated_at, conv_id, best_match))

    candidates.sort(key=lambda item: (-item[0], -item[1], item[2]))
    matches = [item[3] for item in candidates[:clamped_limit]]
    return {
        "status": "ok",
        "terms": terms,
        "matches": matches,
    }
