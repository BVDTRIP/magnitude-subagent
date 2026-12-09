# Beta feedback — manual template

Use this form if the GitHub beta issue form is not yet active. Copy the following into a [new issue](https://github.com/BVDTRIP/magnitude-subagent/issues/new) or reply to the maintainer who invited you. One report per scenario is preferred. Successful, failed and blocked attempts are equally useful.

**Title:** [Beta] TXX — client / model — result

- Commit SHA:
- Host client and version:
- Magnitude version:
- OS / Python / uv:
- CPU / GPU / VRAM / RAM:
- Model ID and quantization:
- Scenario ID (T01–T08):
- Outcome (PASS / FAIL / BLOCKED / SKIPPED):
- Exact steps and sanitized MCP arguments:
- Expected behavior:
- Actual behavior:
- Independent verification (diff, assertions, observed tool calls):
- Elapsed wall time:
- Cloud and local token usage, if measured:
- Optional sanitized logs or screenshots:

Use N/A for unavailable telemetry. A completed call is not a correctness guarantee. For repeated runs, include failures as well as successes. See the [benchmark protocol](BENCHMARK.md).

**Privacy:** remove credentials, absolute personal paths, private code and sensitive transcripts before submitting. For security vulnerabilities, use the private reporting channel in the [security policy](../../SECURITY.md) instead of a public issue.
