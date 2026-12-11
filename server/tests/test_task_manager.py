"""Tests for magnitude_subagent.task_manager."""

from __future__ import annotations

import asyncio

import pytest

from magnitude_subagent.agent_runner import AgentRunRequest, AgentRunResult
from magnitude_subagent.task_manager import TaskManager


def _dummy_req(model: str = "m1") -> AgentRunRequest:
    return AgentRunRequest(
        prompt="hello",
        model=model,
        base_url="http://127.0.0.1:10100/inference/v1",
        mode="chat",
    )


@pytest.mark.asyncio
async def test_fast_task_returns_completed_synchronously():
    tm = TaskManager(max_concurrent=1)

    async def fast_runner(req: AgentRunRequest) -> AgentRunResult:
        return AgentRunResult(
            conversation_id="c1",
            model=req.model,
            text="done",
            tool_calls=[],
            sandbox_active=False,
            elapsed_seconds=0.05,
        )

    res = await tm.start_task(_dummy_req(), fast_runner, wait_seconds=5)
    assert res["status"] == "completed"
    assert res["text"] == "done"
    assert res["conversation_id"] == "c1"
    assert tm.is_busy() is None


@pytest.mark.asyncio
async def test_slow_task_returns_running_and_second_task_returns_busy():
    tm = TaskManager(max_concurrent=1)
    gate = asyncio.Event()

    async def slow_runner(req: AgentRunRequest) -> AgentRunResult:
        await gate.wait()
        return AgentRunResult(
            conversation_id="c1",
            model=req.model,
            text="finished later",
            tool_calls=[{"name": "view_file", "args": {}}],
            sandbox_active=False,
            elapsed_seconds=1.2,
        )

    first = await tm.start_task(_dummy_req("qwen-9b"), slow_runner, wait_seconds=0)
    assert first["status"] == "running"
    assert tm.is_busy() == {"active_task_id": first["task_id"], "active_model": "qwen-9b"}

    second = await tm.start_task(_dummy_req("qwen-9b"), slow_runner, wait_seconds=0)
    assert second["status"] == "busy"
    assert second["active_task_id"] == first["task_id"]
    assert second["active_model"] == "qwen-9b"

    gate.set()
    done = await tm.get_status(first["task_id"], wait_seconds=2)
    assert done["status"] == "completed"
    assert done["text"] == "finished later"
    assert tm.is_busy() is None


@pytest.mark.asyncio
async def test_cancel_task_cancels_inflight_coroutine():
    tm = TaskManager(max_concurrent=1)
    started = asyncio.Event()

    async def hanging_runner(req: AgentRunRequest) -> AgentRunResult:
        started.set()
        await asyncio.sleep(60)
        raise AssertionError("should be cancelled")

    first = await tm.start_task(_dummy_req(), hanging_runner, wait_seconds=0)
    await started.wait()

    cancelled = await tm.cancel_task(first["task_id"])
    assert cancelled["status"] == "cancelled"
    assert tm.is_busy() is None


@pytest.mark.asyncio
async def test_failed_task_reports_error_payload():
    tm = TaskManager(max_concurrent=1)

    async def failing_runner(req: AgentRunRequest) -> AgentRunResult:
        raise RuntimeError("boom")

    res = await tm.start_task(_dummy_req(), failing_runner, wait_seconds=5)
    assert res["status"] == "failed"
    assert "boom" in res["error"]
    assert tm.is_busy() is None


@pytest.mark.asyncio
async def test_unknown_task_id_returns_not_found():
    tm = TaskManager(max_concurrent=1)
    assert (await tm.get_status("missing"))["status"] == "not_found"
    assert (await tm.cancel_task("missing"))["status"] == "not_found"


@pytest.mark.asyncio
async def test_shutdown_all_cancels_all_active_tasks():
    tm = TaskManager(max_concurrent=2)
    started = asyncio.Event()

    async def hanging_runner(req: AgentRunRequest) -> AgentRunResult:
        started.set()
        await asyncio.sleep(60)
        raise AssertionError("should be cancelled")

    first = await tm.start_task(_dummy_req(), hanging_runner, wait_seconds=0)
    await started.wait()
    await tm.shutdown_all()
    status = await tm.get_status(first["task_id"])
    assert status["status"] == "cancelled"
    assert tm.is_busy() is None


@pytest.mark.asyncio
async def test_wait_seconds_zero_reports_immediate_failure_not_running():
    tm = TaskManager(max_concurrent=1)

    async def immediate_fail(req: AgentRunRequest) -> AgentRunResult:
        raise RuntimeError("instant boom")

    res = await tm.start_task(_dummy_req(), immediate_fail, wait_seconds=0)
    assert res["status"] == "failed"
    assert "instant boom" in res["error"]


@pytest.mark.asyncio
async def test_has_active_tasks_detects_any_running_even_when_max_concurrent_gt_1():
    tm = TaskManager(max_concurrent=2)
    gate = asyncio.Event()

    async def slow_runner(req: AgentRunRequest) -> AgentRunResult:
        await gate.wait()
        return AgentRunResult(conversation_id="c1", model=req.model, text="ok")

    first = await tm.start_task(_dummy_req("m1"), slow_runner, wait_seconds=0)
    assert tm.is_busy() is None
    assert tm.has_active_tasks() == {"active_task_id": first["task_id"], "active_model": "m1"}
    gate.set()
    await tm.get_status(first["task_id"], wait_seconds=2)


@pytest.mark.asyncio
async def test_running_task_status_exposes_live_progress():
    tm = TaskManager(max_concurrent=1)
    gate = asyncio.Event()
    reported = asyncio.Event()

    async def streaming_runner(req: AgentRunRequest, on_progress=None) -> AgentRunResult:
        if on_progress is not None:
            on_progress(
                {
                    "phase": "thinking",
                    "thought_chars": 120,
                    "thought_preview": "Analyzing workspace structure...",
                    "tool_calls": [{"name": "list_directory", "args": {}}],
                    "text_chars": 0,
                    "text_preview": "",
                }
            )
            reported.set()
        await gate.wait()
        return AgentRunResult(conversation_id="c1", model=req.model, text="done")

    first = await tm.start_task(_dummy_req("qwen3.8"), streaming_runner, wait_seconds=0)
    await reported.wait()
    st = await tm.get_status(first["task_id"], wait_seconds=0)
    assert st["status"] == "running"
    assert st["progress"]["phase"] == "thinking"
    assert st["progress"]["thought_chars"] == 120
    assert st["progress"]["tool_calls"] == [{"name": "list_directory", "args": {}}]
    assert "last_activity_seconds_ago" in st["progress"]
    gate.set()
    await tm.get_status(first["task_id"], wait_seconds=2)


@pytest.mark.asyncio
async def test_task_manager_prunes_oldest_finished_tasks():
    tm = TaskManager(max_concurrent=1, max_history=2)

    async def fast_runner(req: AgentRunRequest) -> AgentRunResult:
        return AgentRunResult(conversation_id="c", model=req.model, text="ok")

    r1 = await tm.start_task(_dummy_req(), fast_runner, wait_seconds=2)
    r2 = await tm.start_task(_dummy_req(), fast_runner, wait_seconds=2)
    r3 = await tm.start_task(_dummy_req(), fast_runner, wait_seconds=2)

    assert (await tm.get_status(r1["task_id"]))["status"] == "not_found"
    assert (await tm.get_status(r2["task_id"]))["status"] == "completed"
    assert (await tm.get_status(r3["task_id"]))["status"] == "completed"


@pytest.mark.asyncio
async def test_idle_watchdog_cancels_stalled_task():
    tm = TaskManager(max_concurrent=1, max_idle_seconds=0.08)

    async def stalled_runner(_req: AgentRunRequest) -> AgentRunResult:
        await asyncio.sleep(5)
        return AgentRunResult(conversation_id="c", model="m", text="never")

    res = await tm.start_task(_dummy_req(), stalled_runner, wait_seconds=0)
    await asyncio.sleep(0.25)
    status = await tm.get_status(res["task_id"])
    assert status["status"] == "failed"
    assert "idle_timeout" in status["error"]
    assert tm.is_busy() is None





async def test_exclusive_reservation_blocks_ordinary_admission_with_spare_capacity():
    tm = TaskManager(max_concurrent=2)
    token, conflict = await tm.try_reserve("loading", exclusive=True)
    assert token and conflict is None
    ordinary, conflict = await tm.try_reserve("invoke")
    assert ordinary is None
    assert conflict == {"active_task_id": token, "active_model": "loading"}
    await tm.release_reservation(token)
    ordinary, conflict = await tm.try_reserve("invoke")
    assert ordinary and conflict is None


async def test_cancel_waiter_and_shutdown_leave_runner_cleanup_intact():
    tm = TaskManager(max_idle_seconds=0)
    cleanup_started = asyncio.Event()
    release_cleanup = asyncio.Event()
    cleanup_finished = asyncio.Event()

    async def runner(req):
        try:
            await asyncio.Future()
        finally:
            cleanup_started.set()
            await release_cleanup.wait()
            cleanup_finished.set()

    result = await tm.start_task(_dummy_req(), runner, wait_seconds=0)
    task_id = result["task_id"]
    cancel = asyncio.create_task(tm.cancel_task(task_id))
    shutdown = None
    try:
        async with asyncio.timeout(2):
            await cleanup_started.wait()
            cancel.cancel()
            try:
                await cancel
            except asyncio.CancelledError:
                pass
            else:
                raise AssertionError("caller cancellation was swallowed")
            shutdown = asyncio.create_task(tm.shutdown_all())
            await asyncio.sleep(0)
            assert tm.is_busy() is not None
            release_cleanup.set()
            await shutdown
            assert cleanup_finished.is_set()
            assert (await tm.get_status(task_id))["status"] == "cancelled"
    finally:
        release_cleanup.set()
        if shutdown is not None:
            await shutdown
        await tm.shutdown_all()

async def test_initial_and_poll_cancellation_leave_registered_task_running():
    tm = TaskManager(max_idle_seconds=0)
    started = asyncio.Event()
    release = asyncio.Event()

    async def runner(req):
        started.set()
        await release.wait()
        return AgentRunResult(conversation_id="conversation", model=req.model, text="ok")

    initial = asyncio.create_task(tm.start_task(_dummy_req(), runner, wait_seconds=30))
    try:
        async with asyncio.timeout(2):
            await started.wait()
            task_id = tm.has_active_tasks()["active_task_id"]
            initial.cancel()
            with pytest.raises(asyncio.CancelledError):
                await initial
            poll = asyncio.create_task(tm.get_status(task_id, wait_seconds=30))
            await asyncio.sleep(0)
            poll.cancel()
            with pytest.raises(asyncio.CancelledError):
                await poll
            assert (await tm.get_status(task_id))["status"] == "running"
            release.set()
            assert (await tm.get_status(task_id, wait_seconds=1))["status"] == "completed"
    finally:
        release.set()
        await tm.shutdown_all()


async def test_explicit_exclusive_task_stays_exclusive_after_task_start():
    import asyncio
    from magnitude_subagent.agent_runner import AgentRunRequest
    from magnitude_subagent.task_manager import TaskManager
    manager = TaskManager(max_concurrent=3)
    token, conflict = await manager.try_reserve("sidecar", exclusive=True)
    assert token and conflict is None

    async def runner(request):
        await asyncio.Event().wait()

    req = AgentRunRequest(prompt="fixture", model="fixture", base_url="http://127.0.0.1:10100/v1")
    try:
        started = await manager.start_task(req, runner, wait_seconds=0, reservation_token=token, exclusive_task=True)
        assert started["status"] == "running"
        second, conflict = await manager.try_reserve("another")
        assert second is None and conflict["active_task_id"] == started["task_id"]
    finally:
        await manager.shutdown_all()
    assert manager.has_active_tasks() is None


@pytest.mark.asyncio
@pytest.mark.parametrize("tool_calls", [[], [{"name": "view_file", "status": "ok"}]])
async def test_blank_final_answer_is_failed_and_retains_turn_evidence(tool_calls):
    tm = TaskManager(max_concurrent=1)

    async def incomplete_runner(req: AgentRunRequest) -> AgentRunResult:
        return AgentRunResult(
            conversation_id="c1", model=req.model, text="   ",
            tool_calls=tool_calls, elapsed_seconds=0.1,
        )

    result = await tm.start_task(_dummy_req(), incomplete_runner)
    assert result["status"] == "failed"
    assert result["error"] == "empty_final_response"
    assert result["conversation_id"] == "c1"
    assert result["tool_calls"] == tool_calls
    assert result["outcome"] == ("partial" if tool_calls else "failed")
    assert await tm.get_status(result["task_id"]) == result
    assert tm.is_busy() is None


@pytest.mark.asyncio
async def test_budget_stop_reports_partial_output_even_with_nonblank_text():
    tm = TaskManager(max_concurrent=1)

    async def limited_runner(req: AgentRunRequest) -> AgentRunResult:
        return AgentRunResult(
            conversation_id="c1", model=req.model, text="interrupted draft",
            stop_reason="MAX_MODEL_CALLS_EXCEEDED",
        )

    result = await tm.start_task(_dummy_req(), limited_runner)
    assert result["status"] == "failed"
    assert result["error"] == "budget_exhausted"
    assert result["outcome"] == "partial"
    assert result["stop_reason"] == "MAX_MODEL_CALLS_EXCEEDED"
    assert result["text"] == "interrupted draft"


@pytest.mark.asyncio
async def test_failed_stream_retains_bounded_progress_as_partial():
    tm = TaskManager(max_concurrent=1)

    async def broken_runner(req, on_progress):
        on_progress({"tool_calls": [{"name": "view_file", "status": "complete"}],
                     "text_preview": "unfinished reply", "text_chars": 40})
        raise RuntimeError("stream interrupted")

    result = await tm.start_task(_dummy_req(), broken_runner)
    assert result["status"] == "failed"
    assert result["outcome"] == "partial"
    assert result["text"] == "unfinished reply"
    assert result["text_is_preview"] is True
    assert result["tool_calls"] == [{"name": "view_file", "status": "complete"}]
