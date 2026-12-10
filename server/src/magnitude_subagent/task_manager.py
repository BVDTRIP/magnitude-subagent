"""Async task registry, fail-fast concurrency guard, cancellation, and cleanup."""

from __future__ import annotations

import asyncio
import inspect
import os
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from magnitude_subagent.agent_runner import AgentRunRequest, AgentRunResult
from magnitude_subagent.structured_output import InvalidStructuredOutput


@dataclass
class _ManagedTask:
    task_id: str
    model: str
    asyncio_task: asyncio.Task[AgentRunResult]
    conversation_id: str | None = None
    exclusive: bool = False
    started_at: float = field(default_factory=time.monotonic)
    last_activity_at: float = field(default_factory=time.monotonic)
    status: str = "running"
    progress: dict[str, Any] = field(
        default_factory=lambda: {
            "phase": "starting",
            "tool_calls": [],
            "thought_chars": 0,
            "thought_preview": "",
            "text_chars": 0,
            "text_preview": "",
        }
    )
    result: AgentRunResult | None = None
    error: str | None = None
    stop_reason: str | None = None
    watchdog_task: asyncio.Task[None] | None = None


class TaskManager:
    """Manages Magnitude subagent runs with hybrid sync/async wait and concurrency limit."""

    def __init__(
        self,
        max_concurrent: int | None = None,
        max_history: int = 100,
        max_idle_seconds: float | None = None,
    ) -> None:
        if max_concurrent is None:
            raw = os.environ.get("MAGNITUDE_MAX_CONCURRENT_TASKS", "1")
            try:
                max_concurrent = max(1, int(raw))
            except ValueError:
                max_concurrent = 1
        if max_idle_seconds is None:
            raw_idle = os.environ.get("MAGNITUDE_MAX_IDLE_SECONDS", "300")
            try:
                max_idle_seconds = max(0.0, float(raw_idle))
            except ValueError:
                max_idle_seconds = 300.0
        self.max_concurrent = max_concurrent
        self.max_history = max(1, max_history)
        self.max_idle_seconds = max(0.0, float(max_idle_seconds))
        self._tasks: dict[str, _ManagedTask] = {}
        self._reservations: dict[str, tuple[str, bool, str | None]] = {}
        self._lock = asyncio.Lock()

    def _prune_finished(self) -> None:
        finished = [
            (tid, entry.started_at)
            for tid, entry in self._tasks.items()
            if entry.asyncio_task.done()
        ]
        if len(finished) <= self.max_history:
            return
        finished.sort(key=lambda item: item[1])
        excess = len(finished) - self.max_history
        for tid, _ in finished[:excess]:
            self._tasks.pop(tid, None)

    def _active_entries(self) -> list[_ManagedTask]:
        return [t for t in self._tasks.values() if t.status == "running" and not t.asyncio_task.done()]

    def has_active_tasks(self) -> dict[str, Any] | None:
        """Return active task/reservation info if ANY task or model load is in progress."""
        active = self._active_entries()
        if active:
            first = active[0]
            return {
                "active_task_id": first.task_id,
                "active_model": first.model,
            }
        if self._reservations:
            res_id, (res_model, _, _) = next(iter(self._reservations.items()))
            return {
                "active_task_id": res_id,
                "active_model": res_model,
            }
        return None

    def is_busy(self) -> dict[str, Any] | None:
        """Return active task info if concurrency limit is reached, else None."""
        for token, (label, exclusive, _) in self._reservations.items():
            if exclusive:
                return {"active_task_id": token, "active_model": label}
        active = self._active_entries()
        exclusive_task = next((entry for entry in active if entry.exclusive), None)
        if exclusive_task is not None:
            return {"active_task_id": exclusive_task.task_id, "active_model": exclusive_task.model}
        total_in_flight = len(active) + len(self._reservations)
        if total_in_flight >= self.max_concurrent:
            if active:
                first = active[0]
                return {
                    "active_task_id": first.task_id,
                    "active_model": first.model,
                }
            res_id, (res_model, _, _) = next(iter(self._reservations.items()))
            return {
                "active_task_id": res_id,
                "active_model": res_model,
            }
        return None

    def conversation_busy(self, conversation_id: str) -> dict[str, Any] | None:
        for entry in self._active_entries():
            if entry.conversation_id == conversation_id:
                return {"active_task_id": entry.task_id, "active_model": entry.model}
        for token, (label, _, reserved_id) in self._reservations.items():
            if reserved_id == conversation_id:
                return {"active_task_id": token, "active_model": label}
        return None

    async def try_reserve(
        self, label: str = "preflight", exclusive: bool = False,
        conversation_id: str | None = None,
    ) -> tuple[str | None, dict[str, Any] | None]:
        """Atomically reserve a concurrency slot (or exclusive lock for model loading)."""
        async with self._lock:
            conflict = self.has_active_tasks() if exclusive else self.is_busy()
            if conflict is None and conversation_id is not None:
                conflict = self.conversation_busy(conversation_id)
            if conflict is not None:
                return None, conflict
            token = f"res-{uuid.uuid4().hex[:8]}"
            self._reservations[token] = (label, exclusive, conversation_id)
            return token, None

    async def release_reservation(self, token: str | None) -> None:
        if token is None:
            return
        # Registry mutations run on one event loop, with no suspension inside
        # the admission critical sections. Cleanup must also never suspend.
        self._reservations.pop(token, None)

    def _request_stop(self, entry: _ManagedTask, reason: str) -> None:
        if entry.stop_reason is None and not entry.asyncio_task.done():
            entry.stop_reason = reason
            entry.asyncio_task.cancel()

    def _sync_done_state(self, entry: _ManagedTask) -> None:
        """Synchronize entry fields if its asyncio.Task has already completed."""
        t = entry.asyncio_task
        if not t.done():
            return
        if t.cancelled():
            if entry.stop_reason == "idle_timeout":
                entry.status = "failed"
                entry.error = f"idle_timeout: no activity for {self.max_idle_seconds}s"
            else:
                entry.status = "cancelled"
        else:
            exc = t.exception()
            if exc is not None:
                entry.status = "failed"
                entry.error = f"{type(exc).__name__}: {exc}"
            else:
                entry.result = t.result()
                if entry.result.stop_reason is not None:
                    entry.status = "failed"
                    entry.error = "budget_exhausted"
                elif entry.result.text.strip() or entry.result.structured_output is not None:
                    entry.status = "completed"
                else:
                    entry.status = "failed"
                    entry.error = "empty_final_response"

    def _format_entry(self, entry: _ManagedTask) -> dict[str, Any]:
        self._sync_done_state(entry)
        elapsed = round(time.monotonic() - entry.started_at, 3)
        if entry.status == "completed" and entry.result is not None:
            result = {
                "status": "completed",
                "task_id": entry.task_id,
                "conversation_id": entry.result.conversation_id,
                "model": entry.result.model,
                "text": entry.result.text,
                "tool_calls": entry.result.tool_calls,
                "sandbox_active": entry.result.sandbox_active,
                "elapsed_seconds": entry.result.elapsed_seconds,
            }
            if entry.result.usage:
                result["usage"] = entry.result.usage
            if entry.result.child_results:
                result["child_results"] = entry.result.child_results
            if entry.result.structured_output is not None:
                result["structured_output"] = entry.result.structured_output
                result["json_repaired"] = entry.result.json_repaired
            return result
        if entry.status == "failed":
            failure = {
                "status": "failed",
                "task_id": entry.task_id,
                "model": entry.model,
                "error": entry.error or "Unknown error",
                "elapsed_seconds": elapsed,
            }
            if entry.result is not None:
                failure.update(
                    conversation_id=entry.result.conversation_id,
                    text=entry.result.text,
                    tool_calls=entry.result.tool_calls,
                    sandbox_active=entry.result.sandbox_active,
                    elapsed_seconds=entry.result.elapsed_seconds,
                    outcome="partial" if entry.result.text.strip() or entry.result.tool_calls else "failed",
                )
                if entry.result.usage:
                    failure["usage"] = entry.result.usage
                if entry.result.child_results:
                    failure["child_results"] = entry.result.child_results
                if entry.result.stop_reason is not None:
                    failure["stop_reason"] = entry.result.stop_reason
            else:
                tools = entry.progress.get("tool_calls", [])
                preview = entry.progress.get("text_preview", "")
                if preview or tools:
                    failure.update(
                        outcome="partial",
                        text=preview,
                        text_is_preview=bool(preview),
                        tool_calls=tools,
                    )
            return failure
        if entry.status == "cancelled":
            return {
                "status": "cancelled",
                "task_id": entry.task_id,
                "model": entry.model,
                "elapsed_seconds": elapsed,
            }
        progress_view = dict(entry.progress)
        progress_view["last_activity_seconds_ago"] = round(
            max(0.0, time.monotonic() - entry.last_activity_at), 1
        )
        return {
            "status": "running",
            "task_id": entry.task_id,
            "model": entry.model,
            "elapsed_seconds": elapsed,
            "progress": progress_view,
        }

    async def start_task(
        self,
        req: AgentRunRequest,
        runner: Callable[[AgentRunRequest], Awaitable[AgentRunResult]],
        wait_seconds: int = 30,
        reservation_token: str | None = None,
        exclusive_task: bool = False,
    ) -> dict[str, Any]:
        """Start a subagent run, waiting up to `wait_seconds` before returning `running`."""
        async with self._lock:
            if reservation_token is not None:
                self._reservations.pop(reservation_token, None)
            busy = self.has_active_tasks() if exclusive_task else self.is_busy()
            if busy is not None:
                return {"status": "busy", **busy}

            task_id = uuid.uuid4().hex[:12]
            entry_holder: list[_ManagedTask] = []

            def _on_progress(update: dict[str, Any]) -> None:
                if entry_holder:
                    entry_holder[0].progress = dict(update)
                    entry_holder[0].last_activity_at = time.monotonic()

            accepts_progress = "on_progress" in inspect.signature(runner).parameters

            async def _wrapped() -> AgentRunResult:
                try:
                    if accepts_progress:
                        return await runner(req, on_progress=_on_progress)  # type: ignore[call-arg]
                    return await runner(req)
                except InvalidStructuredOutput:
                    raise
                except (TimeoutError, httpx.TimeoutException):
                    if req.output_mode == "json_summary":
                        raise RuntimeError("structured_turn_failed: structured chat deadline exceeded") from None
                    raise
                except Exception:
                    if req.output_mode == "json_summary":
                        raise RuntimeError("structured_turn_failed: structured chat did not complete") from None
                    raise

            async_task = asyncio.create_task(_wrapped(), name=f"magnitude-task-{task_id}")
            entry = _ManagedTask(
                task_id=task_id, model=req.model, asyncio_task=async_task,
                conversation_id=req.conversation_id, exclusive=exclusive_task,
            )
            entry_holder.append(entry)
            self._tasks[task_id] = entry

            if self.max_idle_seconds > 0:
                poll_interval = min(1.0, max(0.02, self.max_idle_seconds / 2.0))

                async def _watchdog() -> None:
                    while not async_task.done():
                        await asyncio.sleep(poll_interval)
                        if async_task.done():
                            return
                        if (time.monotonic() - entry.last_activity_at) >= self.max_idle_seconds:
                            self._request_stop(entry, "idle_timeout")
                            return

                entry.watchdog_task = asyncio.create_task(
                    _watchdog(), name=f"magnitude-watchdog-{task_id}"
                )

            def _on_done(_t: asyncio.Task[AgentRunResult]) -> None:
                if entry.watchdog_task is not None and not entry.watchdog_task.done():
                    entry.watchdog_task.cancel()
                self._sync_done_state(entry)
                self._prune_finished()
            async_task.add_done_callback(_on_done)

        if wait_seconds > 0:
            await asyncio.wait({async_task}, timeout=float(wait_seconds))
        else:
            await asyncio.sleep(0)

        return self._format_entry(entry)

    async def get_status(self, task_id: str, wait_seconds: int = 0) -> dict[str, Any]:
        """Return task state, optionally long-polling up to `wait_seconds`."""
        entry = self._tasks.get(task_id)
        if entry is None:
            return {"status": "not_found", "task_id": task_id}

        if wait_seconds > 0 and not entry.asyncio_task.done():
            await asyncio.wait({entry.asyncio_task}, timeout=float(wait_seconds))

        return self._format_entry(entry)

    async def cancel_task(self, task_id: str) -> dict[str, Any]:
        """Cancel an in-flight task and wait for its coroutine cleanup."""
        entry = self._tasks.get(task_id)
        if entry is None:
            return {"status": "not_found", "task_id": task_id}

        if not entry.asyncio_task.done():
            self._request_stop(entry, "cancelled")
            await asyncio.wait({entry.asyncio_task})

        return self._format_entry(entry)

    async def shutdown_all(self) -> None:
        """Cancel all active tasks cleanly on server shutdown."""
        active = self._active_entries()
        for entry in active:
            self._request_stop(entry, "shutdown")
        if active:
            await asyncio.wait({entry.asyncio_task for entry in active})
            for entry in active:
                self._sync_done_state(entry)
