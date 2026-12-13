"""Unit tests for transcript export, import, and deduplication fingerprinting."""

from __future__ import annotations

from magnitude_subagent.session_export import transcript_fingerprint


def test_transcript_fingerprint_is_deterministic_and_ignores_extra_keys() -> None:
    a = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]
    b = [{"role": "user", "content": "hi", "extra": "ignored"}, {"role": "assistant", "content": "hello"}]
    fp_a = transcript_fingerprint(a)
    assert len(fp_a) == 64
    assert fp_a == fp_a.lower()
    assert fp_a == transcript_fingerprint(b)
    assert fp_a != transcript_fingerprint(list(reversed(a)))
