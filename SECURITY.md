# Security Policy

## Security Model & Default Guardrails

`magnitude-subagent` runs local models as autonomous agents inside your workspace and enforces defense-in-depth defaults:

1. **Loopback-Only Inference by Default (Anti-SSRF):**
   `MAGNITUDE_BASE_URL` only allows loopback hosts (`127.0.0.1`, `localhost`, `::1`) by default. Connecting to a remote inference host requires explicit opt-in via `MAGNITUDE_ALLOW_REMOTE=1`.
2. **Workspace Containment:**
   `coding` mode requires an explicit absolute `workspace` path and enforces `policy.workspace_only(workspaces)` for file tools — even when `allow_shell=True`. Relative workspace paths are rejected.
3. **Shell Execution Opt-In + Cross-Platform Denylist:**
   `run_command` is **denied by default** (`allow_shell=False`). When enabled (`allow_shell=True`), `RunCommandConfig(enable_sandbox=True)` is requested. The runner refuses the turn before sending the prompt unless the SDK reports `sandbox_status.available is True`; it never falls back to host shell execution when this status is missing or unavailable. The SDK status describes its command sandbox, not full isolation of the agent or its MCP servers. The existing denylist also blocks destructive or remote-code-execution shell patterns across Windows, macOS, and Linux (`rm -rf`, `Remove-Item -Recurse -Force`, `git reset --hard`, `git clean -fdx`, `del /s`, `format`, `curl|sh`, `wget|bash`, `iex`/`Invoke-Expression`, `powershell -enc`, `chmod -R 777`, `sudo`, etc.).
4. **Anti-Recursion & Bounded Nesting:**
   - Child MCP allowlists automatically strip `magnitude-subagent`, `maglocal`, and aliased commands invoking `magnitude-subagent`.
   - Optional nested local subagents (`enable_subagents=True`) are clamped to `max_subagent_depth` `1..3`, and read-only child roles (`researcher`, `reviewer`) cannot delegate to `coder`.
5. **No Silent Model Switching & Concurrency Lock:**
   Default concurrency is `MAGNITUDE_MAX_CONCURRENT_TASKS=1` (fail-fast `busy`), and session resumes fail with `model_mismatch` if the loaded Magnitude model changed while `auto_load=False`.
6. **Non-Destructive Installer Backups:**
   `magnitude-subagent install <harness>` preserves the original pre-install `.bak` snapshot without overwriting it on subsequent runs.

## Reporting a Vulnerability

Please report security issues via [GitHub Security Advisories](https://github.com/BVDTRIP/magnitude-subagent/security/advisories/new) or open a private contact with the maintainer rather than posting exploit details in a public issue.
