import hashlib
import importlib.util
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

spec = importlib.util.spec_from_file_location("bfcl_score", Path(__file__).parents[1] / "scripts" / "bfcl_score.py")
assert spec and spec.loader
score = importlib.util.module_from_spec(spec)
spec.loader.exec_module(score)


def stage(root, records):
    artifact = root / score.RESULT_PATH
    artifact.parent.mkdir(parents=True)
    raw = "".join(json.dumps(row) + chr(10) for row in records).encode()
    artifact.write_bytes(raw)
    return artifact, hashlib.sha256(raw).hexdigest()


def test_literal_predictions_preserve_wrong_answer(tmp_path):
    artifact, digest = stage(tmp_path, [
        {"id": "simple_python_1", "result": "math.factorial(number=4)"},
        {"id": "simple_python_0", "result": "calculate_triangle_area(base=10,height=5)"},
    ])
    records = score._read_artifact(tmp_path, digest)
    assert [r["id"] for r in records] == ["simple_python_0", "simple_python_1"]
    assert records[1]["result"] == "math.factorial(number=4)"


@pytest.mark.parametrize("expression", [
    "f(x=1+2)", "f(x=lambda: 1)", "f(x=g())", "f(x=[g()])",
    "f(x={**{}})", "f(*[1])", "f(**{})", "f(x=1,x=2)",
    "f(x=1e999)", "f(x=(1 for i in [1]))", "f(x=1); g()",
])
def test_rejects_nonliteral_expressions(expression):
    with pytest.raises(ValueError):
        score._safe_call(expression)


@pytest.mark.parametrize("records", [
    [],
    [{"id": "agentic_0", "result": "f(x=1)"}],
    [{"id": "simple_python_0", "result": "f(x=1)"}] * 2,
    [{"id": "simple_python_0", "result": "f(x=1)", "extra": True}],
])
def test_bad_records_rejected_before_upstream(tmp_path, monkeypatch, records):
    _, digest = stage(tmp_path, records)
    launch = Mock(side_effect=AssertionError("must not launch"))
    monkeypatch.setattr(score.subprocess, "run", launch)
    with pytest.raises(ValueError):
        score._run(tmp_path, digest)
    launch.assert_not_called()


def test_wrong_hash_never_invokes_upstream(tmp_path, monkeypatch):
    stage(tmp_path, [{"id": "simple_python_0", "result": "f(x=1)"}])
    launch = Mock(side_effect=AssertionError("must not launch"))
    monkeypatch.setattr(score.subprocess, "run", launch)
    with pytest.raises(ValueError, match="SHA-256"):
        score._run(tmp_path, "0" * 64)
    launch.assert_not_called()


def test_upstream_uses_fresh_stage_and_sanitized_config(tmp_path, monkeypatch):
    _, digest = stage(tmp_path, [{"id": "simple_python_0", "result": "f(x=1)"}])
    (tmp_path / ".env").write_text("API_KEY=not-for-evaluator")
    monkeypatch.setenv("OPENAI_API_KEY", "not-for-evaluator")
    monkeypatch.setattr(score.importlib.metadata, "version", lambda name: score.PIN)

    def invoke(argv, *, cwd, env, shell, timeout, check):
        assert cwd != tmp_path and cwd.parent == tmp_path
        assert not (cwd / ".env").exists()
        assert "OPENAI_API_KEY" not in env
        assert env["USERPROFILE"] == str(cwd / "home")
        assert env["BFCL_PROJECT_ROOT"] == str(cwd)
        assert not shell and check and timeout == score.TIMEOUT_SECONDS
        assert "--partial-eval" in argv and "--test-category" in argv
        assert argv[argv.index("--test-category") + 1] == score.CATEGORY
        assert json.loads((cwd / score.RESULT_PATH).read_text()) == {
            "id": "simple_python_0", "result": "f(x=1)",
        }
        output = cwd / "scores" / score.MODEL / "non_live" / score.SCORE_NAME
        output.parent.mkdir(parents=True)
        output.write_text(json.dumps({"total_count": 1, "correct_count": 0, "accuracy": 0.0}))

    monkeypatch.setattr(score.subprocess, "run", invoke)
    result = score._run(tmp_path, digest)
    assert result["fixture_count"] == 1
    assert result["correct_count"] == 0
    assert result["accuracy"] == 0.0
