"""Run the pinned upstream BFCL evaluator on reviewed safe-python-v1 fixture IDs."""
from __future__ import annotations

import argparse
import ast
import hashlib
import ipaddress
import importlib.metadata
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

PIN = "2026.3.23"
CATEGORY = "simple_python"
MODEL = "gorilla-openfunctions-v2"
RESULT_NAME = "BFCL_v4_simple_python_result.json"
RESULT_PATH = Path("results") / MODEL / RESULT_NAME
SCORE_NAME = "BFCL_v4_simple_python_score.json"
LOCAL_CASE_SET = "safe-python-v1"
CASE_SPECS = {
    "simple_python_0": {
        "prompt": "Find the area of a triangle with a base of 10 units and height of 5 units.",
        "name": "calculate_triangle_area",
        "description": "Calculate the area of a triangle given its base and height.",
        "properties": {
            "base": {"type": "integer", "minimum": -1000000, "maximum": 1000000},
            "height": {"type": "integer", "minimum": -1000000, "maximum": 1000000},
            "unit": {"type": "string", "maxLength": 64},
        },
        "required": ("base", "height"), "wrong": {"base": 0, "height": 0},
    },
    "simple_python_1": {
        "prompt": "Calculate the factorial of 5 using math functions.",
        "name": "math.factorial",
        "description": "Calculate the factorial of a given number.",
        "properties": {"number": {"type": "integer", "minimum": 0, "maximum": 20}},
        "required": ("number",), "wrong": {"number": 0},
    },
    "simple_python_2": {
        "prompt": "Calculate the hypotenuse of a right triangle given the lengths of the other two sides as 4 and 5.",
        "name": "math.hypot",
        "description": "Calculate the Euclidean norm of the supplied coordinates.",
        "properties": {
            "x": {"type": "number", "minimum": -1000000, "maximum": 1000000},
            "y": {"type": "number", "minimum": -1000000, "maximum": 1000000},
            "z": {"type": "number", "minimum": -1000000, "maximum": 1000000},
        },
        "required": ("x", "y"), "wrong": {"x": 0, "y": 0},
    },
}
LOCAL_CASE_IDS = tuple(CASE_SPECS)
ALLOWED_IDS = frozenset(CASE_SPECS)
MAX_BYTES = 16_384
MAX_EXPRESSION_CHARS = 2048
TIMEOUT_SECONDS = 120
PINNED_LOCAL_MODEL = "hf:unsloth/Qwen3.5-4B-MTP-GGUF/Qwen3.5-4B-UD-Q4_K_XL.gguf"
DEFAULT_ENDPOINT = "http://127.0.0.1:10100/inference/v1/chat/completions"
INFERENCE_TIMEOUT_SECONDS = 60
MAX_RESPONSE_BYTES = 1_048_576


def _validate_local_endpoint(endpoint: str) -> str:
    if type(endpoint) is not str:
        raise ValueError("Endpoint must be a loopback HTTP chat-completions URL")
    try:
        parsed = urlsplit(endpoint)
        host = parsed.hostname
        loopback = host in {"localhost", "127.0.0.1", "::1"} or bool(host and ipaddress.ip_address(host).is_loopback)
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Endpoint must be a loopback HTTP chat-completions URL") from exc
    if (parsed.scheme != "http" or not loopback or parsed.username or parsed.password
            or parsed.path not in {"/inference/v1/chat/completions", "/v1/chat/completions"} or parsed.query or parsed.fragment
            or (port is not None and not 1 <= port <= 65535)):
        raise ValueError("Endpoint must be a loopback HTTP chat-completions URL")
    return endpoint


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _local_http_transport(endpoint: str, body: bytes, timeout: int) -> bytes:
    request = Request(endpoint, data=body, headers={"Content-Type": "application/json"}, method="POST")
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    with opener.open(request, timeout=timeout) as response:
        raw = response.read(MAX_RESPONSE_BYTES + 1)
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ValueError("Local inference response exceeds size limit")
    return raw


def _strict_json(raw: bytes | str):
    def reject_constant(value):
        raise ValueError(f"Invalid JSON constant: {value}")
    return json.loads(raw, object_pairs_hook=_unique_pairs, parse_constant=reject_constant)


def _infer_local_prediction(case_id: str = "simple_python_0", endpoint: str = DEFAULT_ENDPOINT, transport=None) -> dict:
    """Request one allowlisted fixture call; returned calls are never executed."""
    if case_id not in CASE_SPECS:
        raise ValueError("Unsupported local BFCL case")
    case = CASE_SPECS[case_id]
    endpoint = _validate_local_endpoint(endpoint)
    body = {
        "model": PINNED_LOCAL_MODEL,
        "auto_load": False,
        "messages": [
            {"role": "system", "content": "Select the one provided benchmark function. Do not suggest or request any other operation."},
            {"role": "user", "content": case["prompt"]},
        ],
        "tools": [{"type": "function", "function": {
            "name": case["name"],
            "description": case["description"],
            "parameters": {
                "type": "object", "properties": case["properties"],
                "required": list(case["required"]), "additionalProperties": False,
            },
        }}],
        "tool_choice": {"type": "function", "function": {"name": case["name"]}},
        "temperature": 0,
    }
    send = transport or _local_http_transport
    raw = send(endpoint, json.dumps(body, separators=(",", ":")).encode("utf-8"), INFERENCE_TIMEOUT_SECONDS)
    if not isinstance(raw, (bytes, str)) or len(raw) > MAX_RESPONSE_BYTES:
        raise ValueError("Invalid local inference response")
    response = _strict_json(raw)
    if not isinstance(response, dict) or not isinstance(response.get("choices"), list) or len(response["choices"]) != 1:
        raise ValueError("Expected exactly one chat completion choice")
    choice = response["choices"][0]
    if not isinstance(choice, dict) or choice.get("finish_reason") not in (None, "tool_calls"):
        raise ValueError("Expected a tool-call completion")
    message = choice.get("message")
    if not isinstance(message, dict) or message.get("content") not in (None, ""):
        raise ValueError("Unexpected text response")
    calls = message.get("tool_calls")
    if not isinstance(calls, list) or len(calls) != 1:
        raise ValueError("Expected exactly one function call")
    call = calls[0]
    if not isinstance(call, dict) or call.get("type") != "function" or set(call) - {"id", "type", "function"}:
        raise ValueError("Malformed function call")
    function = call.get("function")
    if not isinstance(function, dict) or function.get("name") != case["name"] or set(function) != {"name", "arguments"}:
        raise ValueError("Unexpected function call")
    arguments = function["arguments"]
    if not isinstance(arguments, str):
        raise ValueError("Function arguments must be JSON text")
    values = _strict_json(arguments)
    _validate_argument_values(case_id, values)
    expression = _format_call(case_id, values)
    return {"id": case_id, "result": expression}


def _format_call(case_id: str, values: dict) -> str:
    case = CASE_SPECS[case_id]
    arguments = ", ".join(f"{key}={values[key]!r}" for key in case["properties"] if key in values)
    return f"{case['name']}({arguments})"


def _fallback_prediction(case_id: str) -> dict:
    return {"id": case_id, "result": _format_call(case_id, CASE_SPECS[case_id]["wrong"])}


def _validate_argument_values(case_id: str, values: dict) -> None:
    case = CASE_SPECS[case_id]
    if not isinstance(values, dict) or set(values) - set(case["properties"]) or not set(case["required"]).issubset(values):
        raise ValueError("Function arguments do not match the fixed fixture schema")
    for key, value in values.items():
        specification = case["properties"][key]
        if specification["type"] == "integer":
            valid = type(value) is int
        elif specification["type"] == "number":
            valid = type(value) in (int, float) and math.isfinite(value)
        else:
            valid = type(value) is str and len(value) <= specification["maxLength"]
        if not valid or (specification["type"] in ("integer", "number") and not specification["minimum"] <= value <= specification["maximum"]):
            raise ValueError(f"Invalid bounded fixture argument: {key}")


def _validate_case_call(case_id: str, expression: str) -> str:
    normalized = _safe_call(expression)
    try:
        call = ast.parse(normalized, mode="eval").body
        values = {keyword.arg: ast.literal_eval(keyword.value) for keyword in call.keywords}
    except (SyntaxError, ValueError, TypeError, RecursionError) as exc:
        raise ValueError("Invalid fixture call") from exc
    if ast.unparse(call.func) != CASE_SPECS[case_id]["name"]:
        raise ValueError("Function is not allowlisted for this fixture")
    _validate_argument_values(case_id, values)
    return normalized


def _generate_local_predictions(endpoint: str = DEFAULT_ENDPOINT, transport=None) -> tuple[list[dict], dict]:
    predictions, statuses = [], []
    for case_id in LOCAL_CASE_IDS:
        try:
            prediction = _infer_local_prediction(case_id, endpoint=endpoint, transport=transport)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            prediction = _fallback_prediction(case_id)
            status = "request_error" if isinstance(exc, OSError) else "invalid_response"
            statuses.append({"id": case_id, "status": status, "reason": str(exc)[:256]})
        else:
            statuses.append({"id": case_id, "status": "ok"})
        predictions.append(prediction)
    return predictions, {"case_set": LOCAL_CASE_SET, "cases": statuses}


def _unique_pairs(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON keys")
    return result


def _reject_constant(value):
    raise ValueError("Non-finite JSON value")


def _safe_call(expression: str) -> str:
    if type(expression) is not str or len(expression) > MAX_EXPRESSION_CHARS:
        raise ValueError("Expected bounded function-call text")
    try:
        call = ast.parse(expression.strip(), mode="eval").body
    except (SyntaxError, RecursionError) as exc:
        raise ValueError("Expected one literal function call") from exc
    if not isinstance(call, ast.Call) or call.args:
        raise ValueError("Only one named function call with keyword arguments is allowed")
    func = call.func
    names = []
    while isinstance(func, ast.Attribute):
        names.append(func.attr)
        func = func.value
    if not isinstance(func, ast.Name):
        raise ValueError("Invalid function name")
    names.append(func.id)
    if len(names) > 3 or any(n.startswith("_") for n in names):
        raise ValueError("Invalid function name")
    keys = [k.arg for k in call.keywords]
    if None in keys or len(set(keys)) != len(keys):
        raise ValueError("Unpacked or duplicate keyword arguments")
    # Reject every executable expression before the upstream AST decoder sees it.
    for keyword in call.keywords:
        for node in ast.walk(keyword.value):
            if isinstance(node, ast.Constant):
                if type(node.value) not in (str, int, float, bool, type(None)):
                    raise ValueError("Unsupported literal")
                if isinstance(node.value, float) and not math.isfinite(node.value):
                    raise ValueError("Non-finite literal")
            elif isinstance(node, ast.Dict):
                if any(k is None for k in node.keys):
                    raise ValueError("Dictionary unpacking is not allowed")
            elif not isinstance(node, (ast.List, ast.Tuple, ast.Load, ast.UnaryOp, ast.USub)):
                raise ValueError("Non-literal argument is not allowed")
        try:
            ast.literal_eval(keyword.value)
        except (ValueError, SyntaxError, TypeError, RecursionError) as exc:
            raise ValueError("Invalid literal argument") from exc
    return ast.unparse(call)


def _validated_predictions(raw: bytes) -> list[dict]:
    if len(raw) > MAX_BYTES:
        raise ValueError("Prediction artifact exceeds size limit")
    records = []
    seen = set()
    for line in raw.decode("utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line, object_pairs_hook=_unique_pairs, parse_constant=_reject_constant)
        if not isinstance(row, dict) or set(row) != {"id", "result"}:
            raise ValueError("Each JSONL row must contain only id and result")
        ident = row["id"]
        if not isinstance(ident, str) or ident not in ALLOWED_IDS or ident in seen:
            raise ValueError("Unknown or duplicate fixture ID")
        seen.add(ident)
        records.append({"id": ident, "result": _validate_case_call(ident, row["result"])})
    if not records:
        raise ValueError("Prediction artifact is empty")
    return sorted(records, key=lambda row: row["id"])


def _read_artifact(root: Path, expected_sha256: str) -> list[dict]:
    if not root.is_dir() or root.is_symlink() or getattr(root, "is_junction", lambda: False)():
        raise ValueError("Artifact root must be a real existing directory")
    if not re.fullmatch(r"[a-fA-F0-9]{64}", expected_sha256):
        raise ValueError("Expected SHA-256 must contain 64 hexadecimal digits")
    child = root
    for part in RESULT_PATH.parts:
        child = child / part
        if child.is_symlink() or getattr(child, "is_junction", lambda: False)():
            raise ValueError("Linked artifact path is not allowed")
    if not child.is_file() or not child.resolve(strict=True).is_relative_to(root.resolve(strict=True)):
        raise ValueError("Missing or out-of-root prediction artifact")
    with child.open("rb") as source:
        raw = source.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Prediction artifact exceeds size limit")
    if hashlib.sha256(raw).hexdigest() != expected_sha256.lower():
        raise ValueError("Staged prediction SHA-256 does not match the supplied digest")
    return _validated_predictions(raw)


def _write_local_predictions(root: Path, endpoint: str, case_set: str = LOCAL_CASE_SET, transport=None) -> tuple[str, dict]:
    if case_set != LOCAL_CASE_SET:
        raise ValueError("Unknown local BFCL case set")
    endpoint = _validate_local_endpoint(endpoint)
    if not root.is_dir() or root.is_symlink() or getattr(root, "is_junction", lambda: False)():
        raise ValueError("Artifact root must be a real existing directory")
    target = root / RESULT_PATH
    manifest_path = root / "bfcl-local-inference-manifest.json"
    current = root
    for part in RESULT_PATH.parts:
        current = current / part
        if current.exists() and (current.is_symlink() or getattr(current, "is_junction", lambda: False)()):
            raise ValueError("Linked artifact path is not allowed")
    if target.exists() or manifest_path.exists() or manifest_path.is_symlink() or getattr(manifest_path, "is_junction", lambda: False)():
        raise ValueError("Refusing to overwrite an existing prediction artifact or manifest")
    predictions, manifest = _generate_local_predictions(endpoint, transport=transport)
    target.parent.mkdir(parents=True, exist_ok=True)
    raw = ("".join(json.dumps(prediction, ensure_ascii=True) + chr(10) for prediction in predictions)).encode("utf-8")
    target.write_bytes(raw)
    manifest.update({"model": PINNED_LOCAL_MODEL, "endpoint": endpoint})
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=True, indent=2) + chr(10), encoding="utf-8")
    return hashlib.sha256(raw).hexdigest(), manifest


def _run(root: Path, expected_sha256: str) -> dict:
    records = _read_artifact(root, expected_sha256)
    if importlib.metadata.version("bfcl-eval") != PIN:
        raise ValueError(f"Expected bfcl-eval=={PIN} in an isolated Python environment")
    stage = Path(tempfile.mkdtemp(prefix="bfcl-score-", dir=root.resolve(strict=True)))
    target = stage / RESULT_PATH
    target.parent.mkdir(parents=True)
    target.write_text("".join(json.dumps(row, ensure_ascii=True) + chr(10) for row in records), encoding="utf-8")
    # New staging root has no .env, other model artifacts, or existing scores.
    # This is configuration isolation, not a network or OS sandbox.
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "SYSTEMDRIVE") if k in os.environ}
    home = stage / "home"
    home.mkdir()
    temp = stage / "temp"
    temp.mkdir()
    env.update(
        HOME=str(home), USERPROFILE=str(home), TEMP=str(temp), TMP=str(temp),
        BFCL_PROJECT_ROOT=str(stage),
        PYTHON_DOTENV_DISABLED="1",
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
    )
    # Restrict Python-level networking and subprocess creation in the evaluator.
    # This is not a native-code/OS sandbox.
    bootstrap = (
        "import sys, runpy\n"
        "def guard(event, args):\n"
        "    if event.startswith(('socket.', 'subprocess.')) or event in ('os.system', 'os.exec', 'os.spawn', 'os.posix_spawn'):\n"
        "        raise PermissionError('Network and subprocess operations disabled in BFCL scorer')\n"
        "sys.addaudithook(guard)\n"
        "sys.argv[0] = 'bfcl_eval'\n"
        "runpy.run_module('bfcl_eval', run_name='__main__')"
    )
    subprocess.run(
        [sys.executable, "-I", "-X", "utf8", "-c", bootstrap, "evaluate",
         "--model", MODEL, "--test-category", CATEGORY, "--result-dir", "results",
         "--score-dir", "scores", "--partial-eval"],
        cwd=stage, env=env, shell=False, timeout=TIMEOUT_SECONDS, check=True,
    )
    scores = list((stage / "scores" / MODEL).rglob(SCORE_NAME))
    if len(scores) != 1 or not scores[0].is_file():
        raise ValueError("Upstream evaluator did not create exactly one expected score file")
    with scores[0].open(encoding="utf-8") as file:
        header = json.loads(file.readline(MAX_BYTES + 1))
    count, correct, accuracy = header["total_count"], header["correct_count"], header["accuracy"]
    if type(count) is not int or count != len(records) or type(correct) is not int or not 0 <= correct <= count or not math.isclose(accuracy, correct / count):
        raise ValueError("Upstream score does not match the staged fixture count")
    return {"category": CATEGORY, "partial": True, "fixture_count": count,
            "correct_count": correct, "accuracy": accuracy, "score_directory": str(stage / "scores")}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact-root", type=Path, required=True)
    parser.add_argument("--sha256")
    parser.add_argument("--infer-local", action="store_true", help="Generate the reviewed safe-python-v1 fixture subset using the pinned local Qwen model")
    parser.add_argument("--case-set", default=LOCAL_CASE_SET, choices=[LOCAL_CASE_SET], help="Versioned safe local fixture subset")
    parser.add_argument("--endpoint", default=DEFAULT_ENDPOINT, help="Loopback OpenAI-compatible chat-completions URL")
    args = parser.parse_args()
    try:
        if args.infer_local:
            if args.sha256:
                parser.error("--sha256 is not used with --infer-local")
            digest, manifest = _write_local_predictions(args.artifact_root, args.endpoint, args.case_set)
        else:
            if not args.sha256:
                parser.error("--sha256 is required unless --infer-local is used")
            digest = args.sha256
            manifest = None
        result = _run(args.artifact_root, digest)
        result["artifact_sha256"] = digest
        if manifest is not None:
            result["inference_manifest"] = manifest
        print(json.dumps(result))
    except (OSError, ValueError, KeyError, TypeError, ImportError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
