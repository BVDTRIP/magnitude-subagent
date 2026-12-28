import asyncio
import json
from pathlib import Path
import sys

import pytest

from magnitude_subagent.workflow_process import WorkerError, _worker_error, run_worker


def test_worker_failure_record_is_bounded_and_structured():
    raw = json.dumps({"_worker_error": {"stage": "model_call", "code": "worker_exception"}}).encode()
    failure = _worker_error(raw)
    assert isinstance(failure, WorkerError)
    assert failure.stage == "model_call"
    assert failure.code == "worker_exception"


def test_worker_failure_parser_rejects_output_and_malformed_records():
    assert _worker_error(b"provider error with secret") is None
    assert _worker_error(b"{}") is None
    assert _worker_error(b" " * 1025) is None
    raw = json.dumps({"_worker_error": {"stage": "provider call", "code": "oops"}}).encode()
    assert _worker_error(raw) is not None
    assert _worker_error(raw).stage == "worker_unknown"


@pytest.mark.asyncio
async def test_run_worker_returns_only_allowlisted_failure_record(tmp_path: Path):
    script = tmp_path / "worker.py"
    script.write_text(
        "import sys\n"
        "sys.stdin.buffer.read()\n"
        "sys.stdout.write('{\"_worker_error\":{\"stage\":\"model_call\",\"code\":\"worker_exception\"}}')\n"
        "raise SystemExit(1)\n",
        encoding="utf-8",
    )
    with pytest.raises(WorkerError, match="model_call:worker_exception"):
        await run_worker(Path(sys.executable), script, b"fixture", tmp_path, {})


@pytest.mark.asyncio
async def test_run_worker_discards_unstructured_child_output(tmp_path: Path):
    script = tmp_path / "worker.py"
    script.write_text(
        "import sys\n"
        "sys.stdin.buffer.read()\n"
        "print('provider body prompt=private api_key=secret-value')\n"
        "raise SystemExit(1)\n",
        encoding="utf-8",
    )
    with pytest.raises(WorkerError, match="worker_exit:nonzero_exit") as caught:
        await run_worker(Path(sys.executable), script, b"fixture", tmp_path, {})
    assert "private" not in str(caught.value)
    assert "secret-value" not in str(caught.value)


@pytest.mark.asyncio
async def test_spawn_failure_raises_worker_error(tmp_path: Path):
    missing_python = tmp_path / "nonexistent-python-binary"
    script = tmp_path / "worker.py"
    script.write_text("print('hi')\n", encoding="utf-8")
    with pytest.raises(WorkerError) as caught:
        await run_worker(missing_python, script, b"fixture", tmp_path, {})
    assert caught.value.stage == "worker_start"
    assert caught.value.code == "spawn_failed"
