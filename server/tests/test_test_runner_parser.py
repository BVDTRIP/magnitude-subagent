"""Tests for multi-framework test runner detector and output parser."""

from __future__ import annotations

import json

import pytest

from magnitude_subagent.agent_runner import SessionStore
from magnitude_subagent.magnitude_client import MagnitudeClient
from magnitude_subagent.main import create_server
from magnitude_subagent.task_manager import TaskManager
from magnitude_subagent.test_runner_parser import (
    MAX_OUTPUT_CHARS,
    command_for_runner,
    detect_runner_from_files,
    parse_test_output,
    sniff_runner,
)


def _extract_payload(call_result) -> dict:
    if isinstance(call_result, dict):
        return call_result
    if isinstance(call_result, tuple) and len(call_result) == 2 and isinstance(call_result[1], dict):
        return call_result[1]
    if isinstance(call_result, list) and call_result:
        first = call_result[0]
        text = getattr(first, "text", None)
        if isinstance(text, str):
            return json.loads(text)
    if hasattr(call_result, "structuredContent") and isinstance(call_result.structuredContent, dict):
        return call_result.structuredContent
    if hasattr(call_result, "content") and call_result.content:
        return json.loads(call_result.content[0].text)
    raise AssertionError(f"Unexpected call_tool return format: {call_result!r}")


def test_detect_runner_from_files_precedence():
    assert detect_runner_from_files(["package.json", "pyproject.toml", "Vitest.Config.TS"]) == "vitest"
    assert detect_runner_from_files(["package.json", "Cargo.toml", "jest.config.js"]) == "cargo"
    assert detect_runner_from_files(["package.json", "pyproject.toml", "jest.config.mjs"]) == "jest"
    assert detect_runner_from_files(["package.json", "pyproject.toml"]) == "pytest"
    assert detect_runner_from_files(["package.json", "pytest.ini"]) == "pytest"
    assert detect_runner_from_files(["package.json", "setup.cfg"]) == "pytest"
    assert detect_runner_from_files(["package.json"]) == "vitest"
    assert detect_runner_from_files(["README.md", "src/app.py"]) == "unknown"

    assert command_for_runner("pytest") == "pytest -v --color=no"
    assert command_for_runner("cargo") == "cargo test --color never"
    assert command_for_runner("vitest") == "npx vitest run --reporter=verbose --no-color"
    assert command_for_runner("jest") == "npx jest --colors=false"
    assert command_for_runner("node") == "node --test"
    assert command_for_runner("unknown") == ""


def test_parse_pytest_counts_passed_failed_skipped_and_extracts_nodeids():
    raw = (
        "============================= test session starts ==============================\r\n"
        "platform win32 -- Python 3.12.1, pytest-8.3.2\r\n"
        "collected 5 items\r\n"
        "\r\n"
        "tests/test_alpha.py::test_ok PASSED                                      [ 20%]\r\n"
        "tests/test_alpha.py::test_bad FAILED                                     [ 40%]\r\n"
        "tests/test_alpha.py::test_skip SKIPPED (not supported)                   [ 60%]\r\n"
        "tests/test_beta.py::TestSuite::test_edge[1] FAILED                       [ 80%]\r\n"
        "tests/test_beta.py::test_pass PASSED                                     [100%]\r\n"
        "\r\n"
        "=========================== short test summary info ============================\r\n"
        "FAILED tests/test_alpha.py::test_bad - AssertionError: expected 1 == 2\r\n"
        "FAILED tests/test_beta.py::TestSuite::test_edge[1] - ValueError: boom\r\n"
        "=================== 2 failed, 2 passed, 1 skipped in 0.42s ====================\r\n"
    )
    parsed = parse_test_output(raw, runner="auto", exit_code=1)
    assert parsed["runner"] == "pytest"
    assert parsed["passed"] is False
    assert parsed["passed_count"] == 2
    assert parsed["failed_count"] == 2
    assert parsed["skipped_count"] == 1
    assert parsed["total"] == 5
    assert parsed["failed_tests"] == [
        "tests/test_alpha.py::test_bad",
        "tests/test_beta.py::TestSuite::test_edge[1]",
    ]
    assert "\r" not in parsed["output_tail"]
    assert "pytest" in parsed["summary"]


def test_parse_vitest_and_cargo_and_node_test_summaries_with_ansi_stripping():
    vitest_raw = (
        "\x1b[32m RUN \x1b[39m v2.1.0 /repo\n\n"
        " \x1b[31m×\x1b[39m src/math.test.ts > add > handles negatives 4ms\n"
        " \x1b[32m✓\x1b[39m src/math.test.ts > add > handles positives 2ms\n\n"
        " Test Files  1 failed | 1 passed (2)\n"
        "      Tests  1 failed | 4 passed | 2 skipped (7)\n"
        "   Duration  310ms\n"
    )
    vitest = parse_test_output(vitest_raw, runner="auto", exit_code=1)
    assert vitest["runner"] == "vitest"
    assert vitest["passed"] is False
    assert vitest["passed_count"] == 4
    assert vitest["failed_count"] == 1
    assert vitest["skipped_count"] == 2
    assert vitest["total"] == 7
    assert "src/math.test.ts > add > handles negatives" in vitest["failed_tests"]
    assert "\x1b[" not in vitest["output_tail"]

    cargo_raw = (
        "running 4 tests\n"
        "test tests::alpha ... ok\n"
        "test tests::beta ... \x1b[31mFAILED\x1b[39m\n"
        "test tests::gamma ... ignored\n"
        "test tests::delta ... ok\n\n"
        "failures:\n\n"
        "---- tests::beta stdout ----\n"
        "thread 'tests::beta' panicked at 'boom'\n\n"
        "test result: FAILED. 2 passed; 1 failed; 1 ignored; 0 measured; 0 filtered out; finished in 0.01s\n"
    )
    cargo = parse_test_output(cargo_raw, runner="auto", exit_code=101)
    assert cargo["runner"] == "cargo"
    assert cargo["passed"] is False
    assert cargo["passed_count"] == 2
    assert cargo["failed_count"] == 1
    assert cargo["skipped_count"] == 1
    assert cargo["total"] == 4
    assert cargo["failed_tests"] == ["tests::beta"]

    node_raw = (
        "TAP version 13\n"
        "ok 1 - adds numbers\n"
        "not ok 2 - rejects null\n"
        "1..2\n"
        "# tests 3\n"
        "# pass 1\n"
        "# fail 1\n"
        "# skipped 1\n"
    )
    node = parse_test_output(node_raw, runner="auto", exit_code=1)
    assert node["runner"] == "node"
    assert node["passed"] is False
    assert node["passed_count"] == 1
    assert node["failed_count"] == 1
    assert node["skipped_count"] == 1
    assert node["total"] == 3
    assert node["failed_tests"] == ["rejects null"]

    jest_raw = (
        "FAIL src/ui.test.ts\n"
        "  ● Button > renders label\n\n"
        "Test Suites: 1 failed, 1 passed, 2 total\n"
        "Tests:       1 failed, 3 passed, 1 skipped, 5 total\n"
        "Ran all test suites.\n"
    )
    jest = parse_test_output(jest_raw, runner="auto", exit_code=1)
    assert jest["runner"] == "jest"
    assert jest["passed"] is False
    assert jest["passed_count"] == 3
    assert jest["failed_count"] == 1
    assert jest["skipped_count"] == 1
    assert jest["total"] == 5
    assert jest["failed_tests"] == ["Button > renders label"]


def test_nonzero_exit_code_forces_passed_false_on_collection_crash():
    crash_output = (
        "============================= test session starts ==============================\n"
        "collected 0 items / 1 error\n"
        "ERROR collecting tests/test_broken.py\n"
        "ImportError while importing test module 'tests/test_broken.py'.\n"
    )
    parsed = parse_test_output(crash_output, runner="auto", exit_code=2)
    assert parsed["runner"] == "pytest"
    assert parsed["passed"] is False
    assert parsed["passed_count"] == 0

    unknown_crash = parse_test_output("Segmentation fault (core dumped)\n", runner="auto", exit_code=139)
    assert unknown_crash["runner"] == "unknown"
    assert unknown_crash["passed"] is False
    assert unknown_crash["total"] == 0

    # Oversized output truncates head at 512_000 chars and still parses trailing summary.
    head = "noise line\n" * 60_000
    assert len(head) > MAX_OUTPUT_CHARS
    oversized = head + "=== 3 passed in 0.05s ===\n"
    capped = parse_test_output(oversized, runner="auto", exit_code=0, tail_lines=5)
    assert capped["runner"] == "pytest"
    assert capped["passed"] is True
    assert capped["passed_count"] == 3
    assert len(capped["output_tail"]) < MAX_OUTPUT_CHARS
    assert sniff_runner("=== 3 passed in 0.05s ===") == "pytest"


@pytest.mark.asyncio
async def test_mcp_parse_test_output_tool_registered(tmp_path):
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "demo"\n', encoding="utf-8")

    server = create_server(
        magnitude_client=MagnitudeClient(base_url="http://127.0.0.1:10100/inference/v1"),
        task_manager=TaskManager(max_concurrent=1),
        session_store=SessionStore(tmp_path),
    )
    tools = {t.name: t for t in await server.list_tools()}
    assert "magnitude_parse_test_output" in tools
    assert tools["magnitude_parse_test_output"].meta is None or tools["magnitude_parse_test_output"].meta == {}

    res = _extract_payload(
        await server.call_tool(
            "magnitude_parse_test_output",
            {
                "output": "=== 4 passed in 0.11s ===",
                "runner": "auto",
                "exit_code": 0,
            },
        )
    )
    assert res["status"] == "ok"
    assert res["runner"] == "pytest"
    assert res["passed"] is True
    assert res["passed_count"] == 4

    # When output has no banner and workspace is given, falls back to detect_runner_from_files.
    fallback = _extract_payload(
        await server.call_tool(
            "magnitude_parse_test_output",
            {
                "output": "compiler error: could not compile `demo`",
                "runner": "auto",
                "exit_code": 101,
                "workspace": str(tmp_path),
            },
        )
    )
    assert fallback["status"] == "ok"
    assert fallback["runner"] == "cargo"
    assert fallback["passed"] is False

    invalid_ws = _extract_payload(
        await server.call_tool(
            "magnitude_parse_test_output",
            {
                "output": "ok",
                "runner": "auto",
                "workspace": "relative/path",
            },
        )
    )
    assert invalid_ws["status"] == "error"
    assert invalid_ws["error"] == "invalid_workspace"
