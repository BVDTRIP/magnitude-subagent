"""Validate opt-in JSON summaries without repairing tool payloads."""

import json
import re
from typing import Any, NoReturn

from json_repair import repair_json


MAX_OUTPUT_CHARS = 4096
MAX_SUMMARY_CHARS = 1000
SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {"summary": {"type": "string", "minLength": 1, "maxLength": MAX_SUMMARY_CHARS}},
    "required": ["summary"],
    "additionalProperties": False,
}


class InvalidStructuredOutput(ValueError):
    def __init__(self) -> None:
        super().__init__("invalid_structured_output: expected one JSON summary object")


def _reject_constant(_: str) -> NoReturn:
    raise InvalidStructuredOutput()


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise InvalidStructuredOutput()
    return obj


def strict_json_loads(value: str | bytes | bytearray) -> Any:
    return json.loads(value, object_pairs_hook=_unique_object, parse_constant=_reject_constant)


def parse_json_summary(text: str) -> tuple[dict[str, str], bool]:
    if not isinstance(text, str) or len(text) > MAX_OUTPUT_CHARS:
        raise InvalidStructuredOutput()
    try:
        # ponytail: only a comma immediately before the final root brace is a candidate.
        # Strictly parsing the entire edited document proves this is the only edit needed.
        candidate, edits = re.subn(r",(?=[ \t\r\n]*\}[ \t\r\n]*\Z)", "", text)
        obj = strict_json_loads(candidate)
        if not isinstance(obj, dict) or obj.keys() != {"summary"}:
            raise InvalidStructuredOutput()
        summary = obj["summary"]
        if not isinstance(summary, str) or len(summary) > MAX_SUMMARY_CHARS or not summary.strip():
            raise InvalidStructuredOutput()
        summary.encode("utf-8")  # JSON escapes can decode into unpaired surrogates.
        if edits and repair_json(text, return_objects=True, strict=True) != obj:
            raise InvalidStructuredOutput()
    except (ValueError, RecursionError):
        raise InvalidStructuredOutput() from None
    return {"summary": summary}, bool(edits)
