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


def test_local_qwen_adapter_sends_pinned_request_and_parses_only_fixture_tool_call():
    response = {
        "choices": [{"message": {"tool_calls": [{
            "id": "call_1", "type": "function", "function": {
                "name": "calculate_triangle_area",
                "arguments": '{"base":10,"height":5,"unit":"units"}',
            },
        }]}}]
    }
    seen = {}

    def transport(url, body, timeout):
        seen.update(url=url, body=json.loads(body), timeout=timeout)
        return json.dumps(response).encode()

    prediction = score._infer_local_prediction(transport=transport)
    assert prediction == {"id": "simple_python_0", "result": "calculate_triangle_area(base=10, height=5, unit='units')"}
    assert seen["url"] == score.DEFAULT_ENDPOINT
    assert seen["timeout"] == score.INFERENCE_TIMEOUT_SECONDS
    assert seen["body"]["model"] == score.PINNED_LOCAL_MODEL
    assert seen["body"]["auto_load"] is False
    assert seen["body"]["tool_choice"] == {"type": "function", "function": {"name": "calculate_triangle_area"}}
    assert [tool["function"]["name"] for tool in seen["body"]["tools"]] == ["calculate_triangle_area"]
    assert seen["body"]["messages"][-1]["content"] == score.CASE_SPECS["simple_python_0"]["prompt"]


@pytest.mark.parametrize("response", [
    {},
    {"choices": [{"message": {"content": "calculate_triangle_area(base=10,height=5)"}}]},
    {"choices": [{"message": {"tool_calls": [{"type": "function", "function": {"name": "other", "arguments": "{}"}}]}}]},
    {"choices": [{"message": {"tool_calls": [{"type": "function", "function": {"name": "calculate_triangle_area", "arguments": '{"base":10,"height":5,"other":"x"}'}}]}}]},
    {"choices": [{"message": {"tool_calls": [{"type": "function", "function": {"name": "calculate_triangle_area", "arguments": '{"base":1+2,"height":5}'}}]}}]},
    {"choices": [{"message": {"tool_calls": [{"type": "function", "function": {"name": "calculate_triangle_area", "arguments": '{"base":10,"height":5}'}}, {"type": "function", "function": {"name": "calculate_triangle_area", "arguments": '{"base":10,"height":5}'}}]}}]},
])
def test_local_qwen_adapter_rejects_malformed_or_unexpected_tool_calls(response):
    def transport(url, body, timeout):
        return json.dumps(response).encode()

    with pytest.raises(ValueError):
        score._infer_local_prediction(transport=transport)


@pytest.mark.parametrize("endpoint", ["https://127.0.0.1/v1/chat/completions", "http://example.com/v1/chat/completions", "http://127.0.0.1:1234/v1/chat/completions?x=1"])
def test_local_qwen_adapter_rejects_noncanonical_endpoint_before_transport(endpoint):
    transport = Mock(side_effect=AssertionError("must not send request"))
    with pytest.raises(ValueError):
        score._infer_local_prediction(endpoint=endpoint, transport=transport)
    transport.assert_not_called()


def test_local_qwen_prediction_is_written_then_scored_as_fixture_only(tmp_path, monkeypatch):
    response = {"choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [{
        "type": "function", "function": {"name": "calculate_triangle_area", "arguments": '{"base":10,"height":5}'},
    }]}}]}
    prediction = score._infer_local_prediction(transport=lambda url, body, timeout: json.dumps(response).encode())
    artifact, digest = stage(tmp_path, [prediction])
    assert score._read_artifact(tmp_path, digest) == [prediction]
    assert artifact.read_text().strip() == json.dumps(prediction)
    assert prediction["id"] == "simple_python_0"

    monkeypatch.setattr(score.importlib.metadata, "version", lambda name: score.PIN)

    def invoke(argv, *, cwd, env, shell, timeout, check):
        staged = json.loads((cwd / score.RESULT_PATH).read_text())
        assert staged == prediction
        output = cwd / "scores" / score.MODEL / "non_live" / score.SCORE_NAME
        output.parent.mkdir(parents=True)
        output.write_text(json.dumps({"total_count": 1, "correct_count": 1, "accuracy": 1.0}))

    monkeypatch.setattr(score.subprocess, "run", invoke)
    result = score._run(tmp_path, digest)
    assert result["fixture_count"] == 1
    assert result["correct_count"] == 1
    assert result["accuracy"] == 1.0


def test_safe_python_v1_requests_all_pinned_bfcl_fixture_prompts_in_order():
    seen = []
    responses = [
        ("calculate_triangle_area", '{"base":10,"height":5,"unit":"units"}'),
        ("math.factorial", '{"number":5}'),
        ("math.hypot", '{"x":4,"y":5}'),
    ]

    def transport(url, body, timeout):
        request = json.loads(body)
        seen.append((request, timeout))
        name, arguments = responses[len(seen) - 1]
        return json.dumps({"choices": [{"message": {"tool_calls": [{
            "type": "function", "function": {"name": name, "arguments": arguments},
        }]}}]}).encode()

    predictions, manifest = score._generate_local_predictions(transport=transport)
    assert [row["id"] for row in predictions] == ["simple_python_0", "simple_python_1", "simple_python_2"]
    assert [row["status"] for row in manifest["cases"]] == ["ok", "ok", "ok"]
    assert [request["messages"][-1]["content"] for request, _ in seen] == [
        score.CASE_SPECS[case_id]["prompt"] for case_id in score.LOCAL_CASE_IDS
    ]
    assert [request["tools"][0]["function"]["name"] for request, _ in seen] == [
        "calculate_triangle_area", "math.factorial", "math.hypot"
    ]
    assert all(request["model"] == score.PINNED_LOCAL_MODEL and request["auto_load"] is False for request, _ in seen)


def test_wrong_answers_are_preserved_and_failed_responses_become_safe_wrong_calls():
    responses = [
        {"choices": [{"message": {"tool_calls": [{"type": "function", "function": {
            "name": "calculate_triangle_area", "arguments": '{"base":9,"height":5}'
        }}]}}]},
        {"choices": [{"message": {"content": "I cannot make a tool call"}}]},
        {"choices": [{"message": {"tool_calls": [{"type": "function", "function": {
            "name": "math.hypot", "arguments": '{"x":4,"y":5,"z":1e999}'
        }}]}}]},
    ]

    def transport(url, body, timeout):
        return json.dumps(responses.pop(0)).encode()

    predictions, manifest = score._generate_local_predictions(transport=transport)
    assert len(predictions) == len(score.LOCAL_CASE_IDS)
    assert predictions[0]["result"] == "calculate_triangle_area(base=9, height=5)"
    assert [item["status"] for item in manifest["cases"]] == ["ok", "invalid_response", "invalid_response"]
    assert predictions[1]["result"] == "math.factorial(number=0)"
    assert predictions[2]["result"] == "math.hypot(x=0, y=0)"
    assert score._validated_predictions(("\n".join(json.dumps(row) for row in predictions) + "\n").encode()) == predictions


def test_local_case_set_writes_every_attempt_and_failure_manifest(tmp_path):
    response = {"choices": [{"message": {"content": "No tool call"}}]}
    digest, manifest = score._write_local_predictions(
        tmp_path, score.DEFAULT_ENDPOINT, transport=lambda url, body, timeout: json.dumps(response).encode()
    )
    artifact = score._read_artifact(tmp_path, digest)
    assert [row["id"] for row in artifact] == list(score.LOCAL_CASE_IDS)
    assert [case["status"] for case in manifest["cases"]] == ["invalid_response"] * 3
    saved_manifest = json.loads((tmp_path / "bfcl-local-inference-manifest.json").read_text())
    assert saved_manifest == manifest
    assert all(row["result"] == score._fallback_prediction(row["id"])["result"] for row in artifact)


@pytest.mark.parametrize("expression", [
    "open(path='secret.txt')", "os.remove(path='x')", "math.factorial(number=1000000)",
    "math.hypot(x=1e999,y=0)", "calculate_triangle_area(base=10,height=5,extra='x')",
])
def test_artifact_cannot_invoke_nonallowlisted_or_unbounded_calls(tmp_path, monkeypatch, expression):
    _, digest = stage(tmp_path, [{"id": "simple_python_0", "result": expression}])
    launch = Mock(side_effect=AssertionError("unsafe call must not reach evaluator"))
    monkeypatch.setattr(score.subprocess, "run", launch)
    with pytest.raises(ValueError):
        score._run(tmp_path, digest)
    launch.assert_not_called()


def test_local_qwen_rejects_duplicate_argument_keys():
    response = {"choices": [{"message": {"tool_calls": [{
        "type": "function", "function": {"name": "calculate_triangle_area", "arguments": '{"base":10,"base":10,"height":5}'},
    }]}}]}
    with pytest.raises(ValueError, match="Duplicate JSON keys"):
        score._infer_local_prediction(transport=lambda url, body, timeout: json.dumps(response).encode())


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
    [{"id": "simple_python_0", "result": "calculate_triangle_area(base=1,height=1)"}] * 2,
    [{"id": "simple_python_0", "result": "calculate_triangle_area(base=1,height=1)", "extra": True}],
])
def test_bad_records_rejected_before_upstream(tmp_path, monkeypatch, records):
    _, digest = stage(tmp_path, records)
    launch = Mock(side_effect=AssertionError("must not launch"))
    monkeypatch.setattr(score.subprocess, "run", launch)
    with pytest.raises(ValueError):
        score._run(tmp_path, digest)
    launch.assert_not_called()


def test_wrong_hash_never_invokes_upstream(tmp_path, monkeypatch):
    stage(tmp_path, [{"id": "simple_python_0", "result": "calculate_triangle_area(base=1,height=1)"}])
    launch = Mock(side_effect=AssertionError("must not launch"))
    monkeypatch.setattr(score.subprocess, "run", launch)
    with pytest.raises(ValueError, match="SHA-256"):
        score._run(tmp_path, "0" * 64)
    launch.assert_not_called()


def test_upstream_uses_fresh_stage_and_sanitized_config(tmp_path, monkeypatch):
    prediction = {"id": "simple_python_0", "result": "calculate_triangle_area(base=1,height=1)"}
    _, digest = stage(tmp_path, [prediction])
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
            "id": "simple_python_0", "result": "calculate_triangle_area(base=1, height=1)",
        }
        output = cwd / "scores" / score.MODEL / "non_live" / score.SCORE_NAME
        output.parent.mkdir(parents=True)
        output.write_text(json.dumps({"total_count": 1, "correct_count": 0, "accuracy": 0.0}))

    monkeypatch.setattr(score.subprocess, "run", invoke)
    result = score._run(tmp_path, digest)
    assert result["fixture_count"] == 1
    assert result["correct_count"] == 0
    assert result["accuracy"] == 0.0


def test_magnitude_endpoint_is_supported_for_the_pinned_fixture():
    endpoint = "http://127.0.0.1:10100/inference/v1/chat/completions"
    assert score._validate_local_endpoint(endpoint) == endpoint
