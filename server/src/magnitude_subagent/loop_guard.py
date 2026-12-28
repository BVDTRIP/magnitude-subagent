"""Pure ReAct loop guard for detecting repetitive or stalled tool-call trajectories."""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence
import json
import re
from typing import Any

_EXECUTABLE_SUFFIXES = (".exe", ".cmd", ".bat", ".ps1")
_MIN_NARRATION_CHARS = 12


def normalize_executable(executable: str) -> str:
    """Normalize an executable name/path by stripping directories, casing, and script suffixes."""
    if not isinstance(executable, str):
        return ""
    cleaned = executable.strip().strip("\"'").rstrip("\\/")
    if not cleaned:
        return ""
    token = re.split(r"[\\/]+", cleaned)[-1].lower()
    for suffix in _EXECUTABLE_SUFFIXES:
        if token.endswith(suffix) and len(token) > len(suffix):
            token = token[: -len(suffix)]
            break
    return token


def _canonical_batch_signature(calls: list[dict[str, Any]]) -> str | None:
    if not calls:
        return None
    normalized: list[dict[str, Any]] = []
    for call in calls:
        raw_name = call.get("name", "")
        if hasattr(raw_name, "value"):
            raw_name = raw_name.value
        entry: dict[str, Any] = {
            "name": str(raw_name or "").strip(),
            "args": call.get("args") if isinstance(call.get("args"), dict) else call.get("args", {}),
        }
        if call.get("server_name"):
            entry["server_name"] = str(call["server_name"])
        normalized.append(entry)
    return json.dumps(normalized, sort_keys=True, default=str, ensure_ascii=True)


class LoopGuard:
    """Stateful detector for repetitive ReAct batches, read cycles, narration, and failure streaks."""

    def __init__(self, *, readonly_window_size: int = 6) -> None:
        self._last_batch_sig: str | None = None
        self._consecutive_batch_count: int = 0
        self._readonly_window: deque[str] = deque(maxlen=readonly_window_size)
        self._last_narration: str | None = None
        self._consecutive_narration_count: int = 0
        self._consecutive_error_rounds: int = 0
        self._exe_failure_streaks: dict[str, int] = {}

    def observe_batch(
        self,
        calls: list[dict[str, Any]],
        *,
        had_error: bool = False,
        mutating: bool = False,
        failed_executables: Sequence[str] = (),
        narration: str = "",
    ) -> dict[str, str]:
        """Record one tool batch and return ok, steer, or halt."""
        batch_sig = _canonical_batch_signature(calls)

        # 1. Consecutive identical batch signature (survives mutations).
        if batch_sig is not None:
            if batch_sig == self._last_batch_sig:
                self._consecutive_batch_count += 1
            else:
                self._last_batch_sig = batch_sig
                self._consecutive_batch_count = 1
        else:
            self._last_batch_sig = None
            self._consecutive_batch_count = 0

        # Mutation epoch: successful mutating call resets read-only cycle & executable streaks.
        if mutating and not had_error:
            self._readonly_window.clear()
            self._exe_failure_streaks.clear()

        # 2. Windowed pure-read batch cycles (last 6 prior read-only batches).
        read_cycle_count = 0
        if not mutating and batch_sig is not None:
            read_cycle_count = sum(1 for sig in self._readonly_window if sig == batch_sig) + 1
            self._readonly_window.append(batch_sig)

        # 3. Repeated non-trivial narration.
        stripped_narration = narration.strip() if isinstance(narration, str) else ""
        if len(stripped_narration) >= _MIN_NARRATION_CHARS:
            norm_narration = re.sub(r"\s+", " ", stripped_narration)
            if norm_narration == self._last_narration:
                self._consecutive_narration_count += 1
            else:
                self._last_narration = norm_narration
                self._consecutive_narration_count = 1
        else:
            self._last_narration = None
            self._consecutive_narration_count = 0

        # 4. Consecutive failing rounds with no success between.
        if had_error:
            self._consecutive_error_rounds += 1
        else:
            self._consecutive_error_rounds = 0

        # 5. Per-executable failure streak (resets only on successful mutating call).
        max_exe_streak = 0
        worst_exe = ""
        if failed_executables:
            seen_in_batch: set[str] = set()
            for raw_exe in failed_executables:
                norm_exe = normalize_executable(raw_exe)
                if not norm_exe or norm_exe in seen_in_batch:
                    continue
                seen_in_batch.add(norm_exe)
                streak = self._exe_failure_streaks.get(norm_exe, 0) + 1
                self._exe_failure_streaks[norm_exe] = streak
                if streak > max_exe_streak:
                    max_exe_streak = streak
                    worst_exe = norm_exe

        # Evaluate halt conditions before steer conditions.
        if self._consecutive_batch_count >= 4:
            return {
                "action": "halt",
                "reason": "Halted: identical tool batch repeated 4 consecutive times.",
            }
        if read_cycle_count >= 4:
            return {
                "action": "halt",
                "reason": "Halted: repetitive read-only tool cycle detected without edits.",
            }
        if self._consecutive_narration_count >= 4:
            return {
                "action": "halt",
                "reason": "Halted: identical narration repeated 4 consecutive times.",
            }
        if self._consecutive_error_rounds >= 6:
            return {
                "action": "halt",
                "reason": "Halted: 6 consecutive failing tool rounds without recovery.",
            }
        if max_exe_streak >= 6:
            return {
                "action": "halt",
                "reason": f"Halted: executable '{worst_exe}' failed 6 times without a mutating fix.",
            }

        # Evaluate steer conditions.
        if self._consecutive_batch_count == 3:
            return {
                "action": "steer",
                "message": "Identical tool batch repeated 3 times; change arguments or approach.",
            }
        if read_cycle_count == 3:
            return {
                "action": "steer",
                "message": "Repetitive read-only tool cycle detected; act on findings or change target.",
            }
        if self._consecutive_narration_count == 3:
            return {
                "action": "steer",
                "message": "Repeated narration 3 times; take a concrete new step or finish.",
            }
        if 3 <= self._consecutive_error_rounds < 6:
            return {
                "action": "steer",
                "message": "Multiple consecutive tool errors; diagnose the cause before retrying.",
            }
        if 3 <= max_exe_streak < 6:
            return {
                "action": "steer",
                "message": f"Executable '{worst_exe}' failed repeatedly; fix the underlying issue first.",
            }

        return {"action": "ok"}
