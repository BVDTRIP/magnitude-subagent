# Optional benchmark: direct vs delegated coding

Purpose: measure the trade-off between direct host-agent execution and delegation through Magnitude Subagent. This protocol is exploratory, not a published performance guarantee.

## Matched conditions

- Record commit, host agent/model/version, Magnitude version, local model ID and quantization, OS, GPU/VRAM, CPU, RAM, profile, available tools and relevant settings.
- Use fresh fixture copies and fresh conversations for each run. Use the same T02/T03 task, acceptance criteria, host model, workspace permissions and time budget in both arms. Avoid unrelated context or background jobs. Disable shell/web unless equally justified in both arms.
- A: instruct the host to do the task itself without Magnitude Subagent. B: instruct the same host to delegate via magnitude_invoke_subagent; record any host verification/repair separately. Count all cloud usage in B, including routing, polling and verification when measurable.
- Optional C: run the same local Magnitude model directly. Match tools, permissions and cutoff with B before interpreting the B/C difference as delegation overhead. Otherwise report C descriptively.
- Record cold-start/model-load separately from warm execution. Alternate A/B and B/A order. Aim for at least 3 paired runs per task; report fewer as exploratory. Preserve unsuccessful runs. Do not compare unlike quantizations or hosts as if matched.

## Metrics

| Field | Measurement |
| --- | --- |
| Correctness | Independent scenario acceptance checks, PASS/FAIL/BLOCKED/SKIPPED |
| End-to-end wall time (s) | Start when the host receives the prompt, stop at final answer or predeclared cutoff |
| Time to first progress (s) | Optional; same definition across runs |
| Cloud input/output tokens | Host/provider usage telemetry when available; distinguish cached tokens and billing if exposed |
| Local generated tokens | Inference telemetry, if exposed |
| Peak VRAM / RAM | Same monitoring tool, sampling method and units |
| Tool calls and failures | Observed call count, errors and retries if exposed |
| Cost | Actual provider billing if available; otherwise N/A (not estimated from an unrelated price) |

Report each attempt, including failures and blocked runs. For matched successful runs report medians and individual paired differences; also report overall success counts by arm. Cloud token saving (%) = 100 * (A - B) / A only when both values are comparable and A > 0. Negative values mean delegation used more. Missing usage is N/A. A single correct result is not proof of general reliability; do not make platform-wide or cost claims from these small samples.

## Copyable results table

| Pair | Task | Arm | Correctness | Wall s | Cloud input | Cloud output | Local tokens | Peak VRAM MiB | Notes |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| 1 | T02 | A | | | | | | | |
| 1 | T02 | B | | | | | | | |

Share a sanitized summary through [beta feedback](https://github.com/BVDTRIP/magnitude-subagent/issues/new?template=beta_feedback.yml). If the issue form is not yet available, use the [manual feedback template](FEEDBACK.md). Include raw data only if it contains no private content.
