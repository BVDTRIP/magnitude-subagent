# Configurable Subagent Roles Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Let callers select the actual registered child roles of the existing SDK harness, with the selection preserved on conversation resume.
**Architecture:** Extend the existing request and session metadata, use the original SDK SubagentConfig/Capabilities, never start another agent runtime. Selection can narrow but never widen the mode's existing permissions.
**Tech stack:** Python, google-antigravity 0.1.24, MCP, pytest.
**Spec:** Feature Transfer Scope V2; source comparison: Jan subagent registry and LU delegated agent controls.
**Baseline:** b9cf076; 294 passed / 7 skipped, warnings treated as errors.

## Constraints and review
- Omitted roles retains the current default. Explicit selection requires enable_subagents=true, at least one unique supported role, and compatibility with parent mode/workspace.
- Coding can register coder only with workspace. Chat/readonly cannot register or reach coder. Child allowed_subagents must be subset of registered roles; no nesting tool when no eligible role remains. Preserve depth 1..3 and existing tool restrictions.
- Never silently broaden a corrupted persisted role list or drop it on resume. No new dependencies, no AGPL code imported, no unrelated worktree edits.
- JSON summary remains tool-free. No auto-enable delegation when a role list is provided.

## Task 1 — SDK-backed role selection
Files: server/src/magnitude_subagent/agent_runner.py, main.py; server/tests/test_feature_transfer_roles.py and test_mcp_server.py.
- [x] RED: assert reviewer-only config registers reviewer and permits only reviewer for nested calls; coder+reviewer selection keeps reviewer read-only and excludes researcher; reject coder in readonly/chat, unknown/duplicate/empty/disabled selection, corrupted shape.
- [x] Implement AgentRunRequest.subagent_roles: list[str] | None = None, validated by build_agent_config; pass narrowed list into _build_child_subagents. Keep capabilities and explicit nested allowlists coherent.
- [x] Add optional subagent_roles to magnitude_invoke_subagent; save list in real runner metadata; restore it in magnitude_send_message. Reject incompatible json_summary and corrupt metadata. Add MCP propagation/resume tests.
- [x] GREEN: run focused suite, full pytest -W error, doctor --offline --json; inspect diff for changes to existing invariants.
- [x] Commit only independently passing changes. GUI controls follow in Task 2; editable profiles/model selection and global settings persistence remain separate work.

Rollback: discard this feature branch or revert its focused commit; no new dependencies or global config changes.

## Task 2 — Expose a real selection in Magnitude Chat
- [x] New-chat selector: Off, Researcher, Reviewer, Both. Chat mode never offers coder. Existing sessions display their persisted selection; editing an existing session is not supported by this slice.
- [x] RED: test the request arguments for all four choices and the metadata label for selected/legacy/unknown sessions. Implement pure helpers in chatState.ts, use existing Astryx DropdownMenu in ChatHeader, connect state and actual MCP invocation in MagnitudeChatPage.
- [x] Run UI tests, typecheck, build and Astryx doctor. Preserve generated HTML bundle. Baseline 59 UI tests passed, typecheck passed. Existing package dependencies reused after exact lockfile hash match; npm script-policy error prevented a fresh install.

## Execution evidence
RED: 12 backend cases failed initially (MCP result fixture adjusted to actual protocol payload and valid UUID); 5 UI cases failed before helper implementation. Additional full-profile case reproduced pre-existing SDK validation error for agent_behavior=None; fixed with SDK AUTONOMOUS default. GREEN: 307 backend passed, 7 unchanged skipped; 64 UI passed; typecheck/build successful; offline doctor successful; Astryx doctor 27 pass, 1 pre-existing warning in IntegrationsPanel, 0 fail. No live model or browser interaction test. No global npm policy change, no new dependencies.
