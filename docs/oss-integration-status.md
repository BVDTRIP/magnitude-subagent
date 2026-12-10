# Native OSS integration scope

The Integrations panel is a read-only server inventory. It checks installed
package versions and the bundled RTK artifact digest, not live inference or
sidecar health. It performs no installs, model loads, provider calls, or
configuration changes. Historical offline probes do not mean a sidecar is
currently installed or enabled.

## Reproducible offline probes (Windows, Python 3.12)

Use a separate environment per component and the respective
server/benchmarks/<component>/requirements-windows-py312.lock with
uv pip sync --require-hashes. Keep all environments outside the core server
venv. Run probes with a fresh working directory and temporary HOME/USERPROFILE,
no provider credentials, no proxy configuration, and tracing disabled.
The Python-level audit hooks are defense in depth, not an OS security boundary.

- PAL: clone the original https://github.com/BeehiveInnovations/pal-mcp-server
  at v9.8.2, commit fa78edca0b6bc04ab00ddf5694d855f1b946b87d.
  Use server/scripts/pal_probe.py --source CHECKOUT --python ISOLATED_PYTHON
  from the core server Python. Expected MCP tool set: chat, codereview,
  listmodels, version. The original source reports 9.8.1. MCP 1.30.0 is
  pinned in the PAL-only environment because MCP 2.x removed its server API.
- Deep Agents 0.7.47: official wheel SHA-256
  1d482f578cd2294579473bc28088fe675c1276eacfb55835050a760f98faa26d.
  Run ISOLATED_PYTHON -I -X utf8 server/scripts/oss_workflow_probe.py deepagents.
  Original StateBackend and LangGraph InMemorySaver retain virtual text across
  an interruption and resume, while a second thread remains empty.
  In-memory state does not demonstrate durability across processes.
- MCP Agent 0.2.6: official wheel SHA-256
  184205d9a16535264497568b3ca2a805c8ac8e36144f6ff4264bdb785d71f745.
  Run ISOLATED_PYTHON -I -X utf8 server/scripts/oss_workflow_probe.py mcp-agent.
  The original MCPApp and FanOut execute two deterministic functions
  under a single-activity asyncio executor, no discovered agents or model.
  MCP 1.30.0 is pinned in this separate environment for compatibility.
- BFCL: see [offline scorer](bfcl-upstream-offline.md).

## Managed single-turn pilots

Three explicit MCP tools use the existing TaskManager and an exclusive task
slot. The default SDK route is unchanged. Set the corresponding environment
variable in the server configuration to the dedicated environment root
containing venv; PAL additionally requires src at the pinned Git commit.
The locks above include the required provider dependencies. The server
does not install or activate these environments automatically.

| Tool | Configuration | Scope |
| --- | --- | --- |
| magnitude_pal_chat | MAGNITUDE_PAL_ROOT | PAL original chat, one turn, no caller file paths or tools |
| magnitude_deepagents_plan | MAGNITUDE_DEEPAGENTS_ROOT | Deep Agents virtual brief/plan, bounded model/tool calls |
| magnitude_mcp_agent_review | MAGNITUDE_MCP_AGENT_ROOT | Original parallel workflow, security/API/test reviews and synthesis, serialized provider activity |

All three were exercised end to end using the original upstream software
and a scripted loopback HTTP provider, not a loaded Magnitude model.
Cancellation tests verify the held HTTP connection closes and the exclusive
slot is released. Explicit local IPv4 HTTP only; no auto-load, cloud
fallback, shell, caller-controlled server or host workspace. The Python
audit hooks are not an OS sandbox. MCP Agent bounds logical provider
activities; upstream SDK retries may produce additional HTTP attempts.
Task IDs support polling/cancellation; results are single-turn, not durable
SDK conversations. Deep Agents uses in-memory checkpoints. PAL codereview,
persistent checkpoint/resume, native router/optimizer and live model
compatibility are still unverified or unimplemented.

Run the opt-in integration tests with MAGNITUDE_TEST_PAL_ROOT,
MAGNITUDE_TEST_DEEPAGENTS_ROOT and MAGNITUDE_TEST_MCP_AGENT_ROOT pointing to
the isolated pinned environments. No live model is needed for these tests.

Microsandbox has no verified runtime path; shell execution requiring isolation
must remain fail-closed. No OS prerequisites are modified by these probes.

## Scope of current product features

JSON Repair is opt-in final summary repair; AST-Grep is inline preview;
RTK OSS is a Windows x64 data-only filter; Guidance validates JSON
after generation, not constrained decoding. The optional Pydantic AI
documentation planner has simulated HTTP verification only.
