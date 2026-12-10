"""Match inline summaries against the fixed product grammar without a model."""

import json
from functools import lru_cache

from magnitude_subagent.structured_output import MAX_SUMMARY_CHARS, strict_json_loads


MAX_INPUT_BYTES = 16_384


@lru_cache(maxsize=1)
def _summary_grammar():
    from guidance import json as guidance_json

    return guidance_json(
        schema={
            "type": "object",
            "properties": {
                "summary": {"type": "string", "minLength": 1, "maxLength": MAX_SUMMARY_CHARS},
            },
            "required": ["summary"],
            "additionalProperties": False,
        },
        whitespace_flexible=True,
    ).ll_grammar()


@lru_cache(maxsize=1)
def _byte_tokenizer():
    from llguidance import LLTokenizer

    return LLTokenizer('byte')


def _matches_summary_grammar(candidate: str) -> bool:
    from llguidance import LLMatcher

    tokenizer = _byte_tokenizer()
    matcher = LLMatcher(tokenizer, _summary_grammar(), log_level=0)
    if matcher.is_error():
        raise RuntimeError('Invalid compiled summary grammar')
    tokens = tokenizer.tokenize_str(candidate)
    return matcher.try_consume_tokens(tokens) == len(tokens) and matcher.is_accepting() and not matcher.is_error()


def validate_json_summary(candidate: str) -> dict[str, str | bool]:
    if len(candidate) > MAX_INPUT_BYTES:
        return {"status": "error", "error": "limit_exceeded"}
    try:
        encoded = candidate.encode("utf-8")
    except UnicodeEncodeError:
        return {"status": "error", "error": "invalid_input"}
    if len(encoded) > MAX_INPUT_BYTES:
        return {"status": "error", "error": "limit_exceeded"}

    invalid = {"status": "ok", "valid": False}
    try:
        obj = strict_json_loads(candidate)
        if not isinstance(obj, dict) or obj.keys() != {"summary"}:
            return invalid
        summary = obj["summary"]
        if not isinstance(summary, str) or not summary.strip() or len(summary) > MAX_SUMMARY_CHARS:
            return invalid
        summary.encode("utf-8")
        # Validate canonical JSON only after strict parsing, without repairing malformed input.
        canonical = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    except (ValueError, RecursionError):
        return invalid
    return {"status": "ok", "valid": _matches_summary_grammar(canonical)}
