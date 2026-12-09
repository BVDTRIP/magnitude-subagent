# Reproducible beta scenarios

Use the [quickstart](QUICKSTART.md). Run T01 and T02 first; the rest are optional. The examples describe MCP tool arguments, not shell commands. Replace WORKSPACE with the absolute path to the copied fixture; never send a real personal path in a public issue.

Use the same ready model throughout unless explicitly testing model mismatch. Initial calls use `profile: lightweight`, `allow_shell: false`, `allow_web: false`, `auto_load: false`, `mcp_servers: []`, `skills: []`. Do not mount external MCP servers. Check the effective configuration of your client. If a call returns `running`, call `magnitude_task_status` with its task_id and wait_seconds (e.g. 10). Record completed, failed, cancelled, busy, error, or your own time-budget cutoff. Record PASS, FAIL, BLOCKED or SKIPPED per scenario; a completed task with incorrect output is FAIL.

| ID | Action | Acceptance |
| --- | --- | --- |
| T01 | Run offline doctor, reload host, call magnitude_status | Doctor succeeds; live status is ok, expected harness and a ready model are visible. If Magnitude is unavailable, report BLOCKED. |
| T02 | Read-only fixture review | Agent reports total 10 and exactly two ledger entries; evidence of file reading; no fixture changes. |
| T03 | Coding fixture change | New function mean(values) returns 2.5 for [1, 4], raises ValueError on an empty list; all original tests remain green; add tests for both cases and independently inspect diff. |
| T04 | Multi-tool exploration | Reads both fixture modules and identifies test_total and test_empty_total; evidence of multiple tool calls if exposed; no edits. |
| T05A | Cancellation | Cancellation reaches a terminal state and frees capacity. |
| T05B | Resume | A completed conversation can be resumed with the same model and retains context. |
| T06 | Nested delegation | Parent requests researcher/reviewer in read-only mode; observed child invocation if exposed, factual result and no writes. No observed invocation = not confirmed. |
| T07 | Direct vs delegated | Compare identical tasks and acceptance criteria using the benchmark protocol. No predefined winner. |
| T08 | Error recovery | Invalid request produces an explicit error and a later valid request still succeeds. |

## T02 — first read-only call

Call `magnitude_invoke_subagent` with:

```json
{
  "workspace": "WORKSPACE",
  "mode": "readonly",
  "profile": "lightweight",
  "allow_shell": false,
  "allow_web": false,
  "auto_load": false,
  "mcp_servers": [],
  "skills": [],
  "prompt": "Read ledger.py. Using the file contents, state how many entries are in SAMPLE and the value returned by total(SAMPLE). Cite the source file. Do not edit anything."
}
```

Independently compare the copied fixture with its initial contents (hash or diff) and record tool evidence if available. A textual claim of reading is not itself proof.

## T03/T04 — coding and multiple reads

Start with a fresh fixture for each run. For T03 use mode coding and the same workspace; prompt: "Implement mean(values) in ledger.py. Raise ValueError on empty input; otherwise return the arithmetic mean. Preserve total and SAMPLE. Add two unittest tests for mean([1, 4]) == 2.5 and mean([]) raising ValueError. Do not edit any other files." Shell remains disabled; run `python -B -m unittest -v` yourself and inspect changed files. Independently run `python -B -c "from ledger import mean; assert mean([1, 4]) == 2.5"` and check that `mean([])` raises ValueError (see the independent check below). For T04 use readonly: "Read ledger.py and test_ledger.py. Identify the two existing test method names and explain what each asserts. Do not edit files." Do not reuse the T03-modified fixture.

### Independent T03 check

From the disposable directory, run the following in a Python interpreter after the agent finishes. Do not rely only on tests created by the model.

```python
from ledger import SAMPLE, total, mean
assert SAMPLE == [4, 6]
assert total(SAMPLE) == 10
assert total([]) == 0
assert mean([1, 4]) == 2.5
try:
    mean([])
except ValueError:
    pass
else:
    raise AssertionError("mean([]) must raise ValueError")
```

## T05A — cancellation

For cancellation, use readonly, wait_seconds: 0 (if accepted by the host), and a bounded request to review the fixture in detail. If it returns a running task_id, call magnitude_cancel_task, then poll magnitude_task_status to observe the terminal state. If it completes before cancellation, mark cancellation SKIPPED and retry at most once. Confirm a subsequent ordinary T02 can run; record a failure if capacity is stuck.

## T05B — continuation

Invoke a fresh T02, save its conversation_id, then call magnitude_send_message with message "What was the total and which file did you inspect?" and auto_load: false. Poll if running; confirm answer 10 and ledger.py. Do not attempt to resume a cancelled session as the required continuation test.

## T06 — bounded nesting

Use T02 arguments, enable_subagents: true and max_subagent_depth: 1. Prompt: "Delegate a read-only inspection of ledger.py to the researcher and ask a reviewer to check the conclusion. Return the number of SAMPLE entries, their total, and the evidence. No writes." Record child dispatch and result if visible; otherwise mark nesting evidence BLOCKED even if the answer is correct. Some local models may not reliably invoke child tools.

## T08 — safe negative test

With the model ready, invoke with mode coding and a relative workspace such as "relative-fixture". Expect invalid_request rather than task execution. Then run valid T02. Do not stop a shared inference server or intentionally exhaust GPU memory. If error codes differ, report the actual structured response.

For each scenario record model, commit, OS, harness, tool arguments (redacted), observed status, correctness, wall time and reproduction notes. Never include secret-bearing full transcripts.
