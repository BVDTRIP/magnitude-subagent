"""Structured multi-framework test runner detector and output parser."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any, Literal

RunnerKind = Literal["vitest", "pytest", "cargo", "jest", "node", "unknown"]

MAX_OUTPUT_CHARS = 512_000
_VALID_RUNNERS: frozenset[str] = frozenset({"vitest", "pytest", "cargo", "jest", "node", "unknown"})
_RUNNER_COMMANDS: dict[str, str] = {
    "pytest": "pytest -v --color=no",
    "cargo": "cargo test --color never",
    "vitest": "npx vitest run --reporter=verbose --no-color",
    "jest": "npx jest --colors=false",
    "node": "node --test",
    "unknown": "",
}

_ANSI_CSI_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")

# Sniffing patterns (applied after ANSI stripping and CRLF normalization)
_SNIFF_JEST_SUITES_RE = re.compile(r"(?m)^\s*Test Suites:\s+")
_SNIFF_JEST_TESTS_RE = re.compile(r"(?m)^\s*Tests:\s+\d+")
_SNIFF_JEST_RAN_ALL_RE = re.compile(r"(?m)^\s*Ran all test suites\.?\s*$")

_SNIFF_VITEST_BANNER_RE = re.compile(r"(?m)^\s*(?:RUN|DEV)\s+v\d+\.\d+")
_SNIFF_VITEST_FILES_RE = re.compile(r"(?m)^\s*Test Files\s+\d+\b")
_SNIFF_VITEST_TESTS_RE = re.compile(r"(?m)^\s*Tests\s+\d+\s+(?:failed|passed|skipped|todo)\b")
_SNIFF_VITEST_DURATION_RE = re.compile(r"(?m)^\s*Duration\s+\d+")

_SNIFF_CARGO_RESULT_RE = re.compile(r"(?m)^test result:\s+(?:ok|FAILED)\.\s+\d+\s+passed;\s+\d+\s+failed;")
_SNIFF_CARGO_RUNNING_RE = re.compile(r"(?m)^running\s+\d+\s+tests?\b")
_SNIFF_CARGO_CASE_RE = re.compile(r"(?m)^test\s+\S+\s+\.\.\.\s+(?:ok|FAILED|ignored)\s*$")

_SNIFF_PYTEST_START_RE = re.compile(r"(?m)^=+\s+test session starts\s+=+")
_SNIFF_PYTEST_SUMMARY_RE = re.compile(
    r"(?m)^=+\s+(?:.*?\b\d+\s+(?:passed|failed|skipped|errors?|xfailed|xpassed|deselected)\b.*|no tests ran)\s+in\s+[\d.]+s\s+=+$"
)
_SNIFF_PYTEST_COLLECTED_RE = re.compile(r"(?m)^collected\s+\d+\s+items?\b")

_SNIFF_NODE_SUMMARY_RE = re.compile(r"(?m)^(?:#|ℹ)\s+(?:tests|pass|fail)\s+\d+\b")

# Per-runner parsing regexes
_PYTEST_SUMMARY_RE = re.compile(r"(?m)^=+\s+(.+?)\s+in\s+[\d.]+s\s+=+$")
_PYTEST_SUMMARY_FAILED_RE = re.compile(r"(?m)^(?:FAILED|ERROR)\s+(.+?)(?:\s+-\s+.*)?$")
_PYTEST_VERBOSE_FAILED_RE = re.compile(r"(?m)^([^\s]+::[^\s]+)\s+(?:FAILED|ERROR)\b")

_VITEST_TESTS_LINE_RE = re.compile(r"(?m)^\s*Tests\s+(.+)$")
_VITEST_FILES_LINE_RE = re.compile(r"(?m)^\s*Test Files\s+(.+)$")
_VITEST_CROSS_FAILED_RE = re.compile(r"(?m)^\s*[×✗]\s+(.+?)(?:\s+\d+(?:\.\d+)?m?s)?\s*$")
_VITEST_FAIL_HEADER_RE = re.compile(r"(?m)^\s*FAIL\s+(.+?\s+>.+?)(?:\s+\[.*\])?\s*$")

_JEST_TESTS_LINE_RE = re.compile(r"(?m)^\s*Tests:\s+(.+)$")
_JEST_BULLET_FAILED_RE = re.compile(r"(?m)^\s*●\s+(.+?)\s*$")
_JEST_FAIL_FILE_RE = re.compile(r"(?m)^\s*FAIL\s+(.+?)\s*$")

_CARGO_RESULT_RE = re.compile(
    r"(?m)^test result:\s+(?:ok|FAILED)\.\s+(\d+)\s+passed;\s+(\d+)\s+failed;\s+(\d+)\s+ignored;"
)
_CARGO_CASE_FAILED_RE = re.compile(r"(?m)^test\s+(.+?)\s+\.\.\.\s+FAILED\s*$")
_CARGO_STDOUT_FAILED_RE = re.compile(r"(?m)^----\s+(.+?)\s+stdout\s+----\s*$")

_NODE_TESTS_RE = re.compile(r"(?m)^(?:#|ℹ)\s+tests\s+(\d+)\b")
_NODE_PASS_RE = re.compile(r"(?m)^(?:#|ℹ)\s+pass\s+(\d+)\b")
_NODE_FAIL_RE = re.compile(r"(?m)^(?:#|ℹ)\s+fail\s+(\d+)\b")
_NODE_SKIP_RE = re.compile(r"(?m)^(?:#|ℹ)\s+(?:skipped|todo|cancelled)\s+(\d+)\b")
_NODE_TAP_FAIL_RE = re.compile(r"(?m)^not ok\s+\d+\s+-\s+(.+?)\s*$")
_NODE_SPEC_FAIL_RE = re.compile(r"(?m)^\s*[✖✗]\s+(.+?)(?:\s+\(\d+(?:\.\d+)?m?s\))?\s*$")


def _normalize_output(output: str) -> str:
    text = output[-MAX_OUTPUT_CHARS:] if len(output) > MAX_OUTPUT_CHARS else output
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return _ANSI_CSI_RE.sub("", text)


def _dedupe(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        cleaned = item.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


def _extract_count(text: str, label_pattern: str) -> int:
    matches = re.findall(rf"\b(\d+)\s+{label_pattern}\b", text)
    return int(matches[-1]) if matches else 0


def detect_runner_from_files(filenames: Iterable[str]) -> RunnerKind:
    """Infer the primary test runner from workspace filenames using LU precedence."""
    names = {
        raw.strip().replace("\\", "/").rsplit("/", 1)[-1].lower()
        for raw in filenames
        if isinstance(raw, str) and raw.strip()
    }
    if any(name.startswith("vitest.config.") for name in names):
        return "vitest"
    if "cargo.toml" in names:
        return "cargo"
    if any(name.startswith("jest.config.") for name in names):
        return "jest"
    if any(name in {"pyproject.toml", "pytest.ini", "setup.cfg"} for name in names):
        return "pytest"
    if "package.json" in names:
        return "vitest"
    return "unknown"


def command_for_runner(runner: RunnerKind) -> str:
    """Return the non-interactive, no-color test command for the given runner."""
    return _RUNNER_COMMANDS.get(runner, "")


def sniff_runner(output: str) -> RunnerKind:
    """Detect the test runner from raw output banners and summary lines."""
    text = _normalize_output(output)
    if _SNIFF_JEST_SUITES_RE.search(text) or (
        _SNIFF_JEST_TESTS_RE.search(text) and _SNIFF_JEST_RAN_ALL_RE.search(text)
    ):
        return "jest"
    if (
        _SNIFF_VITEST_BANNER_RE.search(text)
        or _SNIFF_VITEST_FILES_RE.search(text)
        or (_SNIFF_VITEST_TESTS_RE.search(text) and _SNIFF_VITEST_DURATION_RE.search(text))
    ):
        return "vitest"
    if _SNIFF_CARGO_RESULT_RE.search(text) or (
        _SNIFF_CARGO_RUNNING_RE.search(text) and _SNIFF_CARGO_CASE_RE.search(text)
    ):
        return "cargo"
    if (
        _SNIFF_PYTEST_START_RE.search(text)
        or _SNIFF_PYTEST_SUMMARY_RE.search(text)
        or _SNIFF_PYTEST_COLLECTED_RE.search(text)
    ):
        return "pytest"
    if _SNIFF_NODE_SUMMARY_RE.search(text):
        return "node"
    return "unknown"


def _parse_pytest(text: str) -> tuple[int, int, int, int, list[str]]:
    summary_matches = _PYTEST_SUMMARY_RE.findall(text)
    passed_count = 0
    failed_count = 0
    skipped_count = 0
    if summary_matches:
        inner = summary_matches[-1]
        passed_count = _extract_count(inner, "passed")
        failed_count = _extract_count(inner, "failed") + _extract_count(inner, "errors?")
        skipped_count = _extract_count(inner, "skipped")

    raw_failed: list[str] = []
    for match in _PYTEST_SUMMARY_FAILED_RE.findall(text):
        item = match.strip()
        if item.startswith("collecting "):
            item = item[len("collecting "):].strip()
        if item:
            raw_failed.append(item)
    for match in _PYTEST_VERBOSE_FAILED_RE.findall(text):
        raw_failed.append(match.strip())

    failed_tests = _dedupe(raw_failed)
    if not summary_matches and failed_tests:
        failed_count = max(failed_count, len(failed_tests))
    total = passed_count + failed_count + skipped_count
    return total, passed_count, failed_count, skipped_count, failed_tests


def _parse_vitest(text: str) -> tuple[int, int, int, int, list[str]]:
    lines = _VITEST_TESTS_LINE_RE.findall(text) or _VITEST_FILES_LINE_RE.findall(text)
    passed_count = 0
    failed_count = 0
    skipped_count = 0
    total = 0
    if lines:
        line = lines[-1]
        passed_count = _extract_count(line, "passed")
        failed_count = _extract_count(line, "failed")
        skipped_count = _extract_count(line, "skipped") + _extract_count(line, "todo")
        total_match = re.search(r"\((\d+)\)\s*$", line)
        total = int(total_match.group(1)) if total_match else (passed_count + failed_count + skipped_count)

    failed_tests = _dedupe(
        _VITEST_CROSS_FAILED_RE.findall(text) or _VITEST_FAIL_HEADER_RE.findall(text)
    )
    return total, passed_count, failed_count, skipped_count, failed_tests


def _parse_jest(text: str) -> tuple[int, int, int, int, list[str]]:
    lines = _JEST_TESTS_LINE_RE.findall(text)
    passed_count = 0
    failed_count = 0
    skipped_count = 0
    total = 0
    if lines:
        line = lines[-1]
        passed_count = _extract_count(line, "passed")
        failed_count = _extract_count(line, "failed")
        skipped_count = (
            _extract_count(line, "skipped")
            + _extract_count(line, "pending")
            + _extract_count(line, "todo")
        )
        total_count = _extract_count(line, "total")
        total = total_count or (passed_count + failed_count + skipped_count)

    failed_tests = _dedupe(
        _JEST_BULLET_FAILED_RE.findall(text) or _JEST_FAIL_FILE_RE.findall(text)
    )
    return total, passed_count, failed_count, skipped_count, failed_tests


def _parse_cargo(text: str) -> tuple[int, int, int, int, list[str]]:
    passed_count = 0
    failed_count = 0
    skipped_count = 0
    for passed_s, failed_s, ignored_s in _CARGO_RESULT_RE.findall(text):
        passed_count += int(passed_s)
        failed_count += int(failed_s)
        skipped_count += int(ignored_s)

    failed_tests = _dedupe(
        [*_CARGO_CASE_FAILED_RE.findall(text), *_CARGO_STDOUT_FAILED_RE.findall(text)]
    )
    total = passed_count + failed_count + skipped_count
    return total, passed_count, failed_count, skipped_count, failed_tests


def _parse_node(text: str) -> tuple[int, int, int, int, list[str]]:
    tests_matches = _NODE_TESTS_RE.findall(text)
    pass_matches = _NODE_PASS_RE.findall(text)
    fail_matches = _NODE_FAIL_RE.findall(text)
    skip_matches = _NODE_SKIP_RE.findall(text)

    passed_count = int(pass_matches[-1]) if pass_matches else 0
    failed_count = int(fail_matches[-1]) if fail_matches else 0
    skipped_count = sum(int(m) for m in skip_matches)
    total = int(tests_matches[-1]) if tests_matches else (passed_count + failed_count + skipped_count)

    failed_tests = _dedupe(
        [*_NODE_TAP_FAIL_RE.findall(text), *_NODE_SPEC_FAIL_RE.findall(text)]
    )
    return total, passed_count, failed_count, skipped_count, failed_tests


_PARSERS = {
    "pytest": _parse_pytest,
    "vitest": _parse_vitest,
    "jest": _parse_jest,
    "cargo": _parse_cargo,
    "node": _parse_node,
}


def parse_test_output(
    output: str,
    *,
    runner: str = "auto",
    exit_code: int | None = None,
    tail_lines: int = 40,
) -> dict[str, Any]:
    """Normalize and parse raw test runner output into structured counts and failure names."""
    normalized = _normalize_output(output)
    requested = (runner or "auto").strip().lower()
    if requested == "auto":
        resolved_runner: RunnerKind = sniff_runner(normalized)
    elif requested in _VALID_RUNNERS:
        resolved_runner = requested  # type: ignore[assignment]
    else:
        resolved_runner = "unknown"

    parser = _PARSERS.get(resolved_runner)
    if parser is not None:
        total, passed_count, failed_count, skipped_count, failed_tests = parser(normalized)
    else:
        total, passed_count, failed_count, skipped_count, failed_tests = 0, 0, 0, 0, []

    if exit_code is not None and exit_code != 0:
        passed = False
    elif failed_count > 0 or bool(failed_tests):
        passed = False
    elif exit_code == 0:
        passed = True
    else:
        passed = total > 0

    lines = normalized.splitlines()
    if tail_lines <= 0:
        output_tail = ""
    else:
        clamped_tail = min(int(tail_lines), 500)
        output_tail = "\n".join(lines[-clamped_tail:])

    state = "passed" if passed else "failed"
    exit_note = f", exit_code={exit_code}" if (exit_code is not None and exit_code != 0) else ""
    summary = (
        f"{resolved_runner}: {state} "
        f"({passed_count} passed, {failed_count} failed, {skipped_count} skipped, total {total}{exit_note})"
    )
    return {
        "runner": resolved_runner,
        "passed": passed,
        "total": total,
        "passed_count": passed_count,
        "failed_count": failed_count,
        "skipped_count": skipped_count,
        "failed_tests": failed_tests,
        "output_tail": output_tail,
        "summary": summary,
    }
