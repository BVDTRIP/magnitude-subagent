import json

import pytest

from magnitude_subagent.guidance_validation import validate_json_summary


@pytest.mark.parametrize("candidate", [
    '{"summary":"ready"}',
    '\n{\t"summary" : "caf\\u00e9"\n}\r\n',
    json.dumps({"summary": "a" * 1000}),
])
def test_accepts_complete_fixed_summary(candidate):
    assert validate_json_summary(candidate) == {"status": "ok", "valid": True}


@pytest.mark.parametrize("candidate", [
    '{"summary":"ready",}',
    '{"summary":"ready"',
    '{"summary":"ready"} {}',
    '{"summary":"first","summary":"second"}',
    '{"summary":"ready","extra":true}',
    '{"summary":42}',
    '{"summary":" \\t"}',
    '{"summary":"\\ud800"}',
    json.dumps({"summary": "a" * 1001}),
    'https://example.invalid/fixture.json',
])
def test_rejects_mismatches_without_repair(candidate):
    assert validate_json_summary(candidate) == {"status": "ok", "valid": False}


def test_bounds_utf8_before_matching(monkeypatch):
    from magnitude_subagent import guidance_validation as module

    def must_not_match():
        pytest.fail("overlimit or invalid UTF-8 input reached the grammar")

    monkeypatch.setattr(module, "_summary_grammar", must_not_match)
    overlimit = validate_json_summary("é" * module.MAX_INPUT_BYTES)
    malformed = validate_json_summary("\ud800")
    assert overlimit["error"] == "limit_exceeded"
    assert malformed["error"] == "invalid_input"


def test_match_result_is_required(monkeypatch):
    from magnitude_subagent import guidance_validation as module

    def reject(candidate):
        assert candidate == '{"summary":"ready"}'
        return False

    monkeypatch.setattr(module, "_matches_summary_grammar", reject)
    assert validate_json_summary('{"summary":"ready"}') == {"status": "ok", "valid": False}


@pytest.mark.parametrize("value", ["\U0001f600" * 1000, "caf\u00e9", "a\\b", "<s>"])
def test_accepts_unicode_and_literal_token_text(value):
    for ensure_ascii in (True, False):
        assert validate_json_summary(json.dumps({"summary": value}, ensure_ascii=ensure_ascii)) == {
            "status": "ok", "valid": True,
        }


def test_native_matcher_requires_entire_input():
    from magnitude_subagent.guidance_validation import _matches_summary_grammar

    assert _matches_summary_grammar('{"summary":"ready"}')
    assert not _matches_summary_grammar('{"summary":"ready"}{}')
    assert not _matches_summary_grammar('{"summary":"ready"')
    assert not _matches_summary_grammar(json.dumps({"summary": "a" * 1001}))
