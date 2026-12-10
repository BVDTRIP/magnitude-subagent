"""Run the pinned upstream BFCL evaluator on two non-executable fixture IDs."""
from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

PIN = "2026.3.23"
CATEGORY = "simple_python"
MODEL = "gorilla-openfunctions-v2"
RESULT_NAME = "BFCL_v4_simple_python_result.json"
RESULT_PATH = Path("results") / MODEL / RESULT_NAME
SCORE_NAME = "BFCL_v4_simple_python_score.json"
ALLOWED_IDS = frozenset({"simple_python_0", "simple_python_1"})
MAX_BYTES = 16_384
MAX_EXPRESSION_CHARS = 2048
TIMEOUT_SECONDS = 120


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
        records.append({"id": ident, "result": _safe_call(row["result"])})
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
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(_run(args.artifact_root, args.sha256)))
    except (OSError, ValueError, KeyError, TypeError, ImportError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
