# Magnitude Subagent beta testing

Help us evaluate real local-model delegation, including unsuccessful runs. You can participate without contributing code. Start with T01 and T02 in [test scenarios](TEST_SCENARIOS.md); choose advanced tests only if you have time.

## 1. Prepare

- Read the [project quickstart](../../README.md#quickstart) and [security policy](../../SECURITY.md).
- Start Magnitude with a compatible local model in the Ready state. Record the exact model ID, quantization (if known), Magnitude version, host client version, OS, CPU/GPU, RAM and VRAM.
- Use Python 3.11–3.13 and uv. Use a disposable workspace, never private repositories or production files. Keep shell, web and external MCP access disabled for initial tests.

## 2. Install and record the baseline

From a fresh clone of the default branch. **Preview testers:** if this guide is not yet on the default branch, use `git clone --branch docs/beta-testing-kit https://github.com/BVDTRIP/magnitude-subagent.git` instead of the first command below. Record the actual commit you test.
```bash
git clone https://github.com/BVDTRIP/magnitude-subagent.git
cd magnitude-subagent
git rev-parse HEAD
uv --directory server sync
uv --directory server run magnitude-subagent harnesses
uv --directory server run --no-sync magnitude-subagent doctor --offline --json
```

Record the commit and doctor result. Offline doctor checks configuration, not live inference. Select the correct profile from the README; Codex example:

```bash
uv --directory server run magnitude-subagent install codex --dry-run
uv --directory server run magnitude-subagent install codex
```

Inspect the dry-run before applying. Reload the client, call `magnitude_status` and confirm reachability, active model and harness. Record errors rather than repeatedly reinstalling. The generic profile prints manual registration instructions; follow them if using it.

## 3. First test

Copy the contents of [fixture](fixture/) into a new, empty disposable directory outside your main projects. Record its absolute path locally; redact that path from public reports. Run the initial tests from that directory:
```bash
python -B -m unittest -v
```

Use the tool arguments in [T01/T02](TEST_SCENARIOS.md). If a call returns running, poll by task ID until a terminal state, or stop after your chosen time budget. Do not equate completed with correct.

## 4. Report and clean up

- [Open a beta feedback issue](https://github.com/BVDTRIP/magnitude-subagent/issues/new?template=beta_feedback.yml) once the issue form is available on the default branch. Until then, copy the [manual feedback template](FEEDBACK.md) into a regular issue or send it through the maintainer's existing contact channel.
- Include test IDs, expected/observed results, reproducible steps and sanitized logs. Do not publish tokens, personal paths, private code, sensitive transcripts or vulnerability details. Follow SECURITY.md for security reports.
- If comparing configurations, use the [benchmark protocol](BENCHMARK.md). Missing telemetry is N/A, never zero.
- To remove an installer-managed registration, use the matching profile's uninstall command (e.g. `uv --directory server run magnitude-subagent uninstall codex`), inspect the result and reload the client. Generic/manual registration may require manual removal. Keep backups until you have checked restoration.

This program is an invitation for independent feedback, not a claim that every OS, GPU, client or model has been validated.
