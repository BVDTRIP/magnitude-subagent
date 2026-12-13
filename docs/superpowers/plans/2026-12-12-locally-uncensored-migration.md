# Locally Uncensored Capability Migration Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans or superpowers:subagent-driven-development to complete and verify each implementation unit.

**Goal:** Deliver each transferable Locally Uncensored behavior through the normal entry points of Magnitude Subagent.

**Architecture:** Keep the SDK runner, model client, task manager and MCP hosts as the execution foundation. Give durable data an explicit owner and format. Build end-to-end units through the existing MCP chat surface and expose documented MCP interfaces where appropriate.

**Tech stack:** Python, Antigravity SDK, Model Context Protocol, React/TypeScript.

## 1. Complete the source baseline

- [x] Pin revisions and license decisions in the migration report.
- [x] Record Magnitude tests and run upstream contracts for executor, registry and workflows.
- [ ] Trace shipped web assets and native Tauri commands, and correlate the release tag with the source revision.
- [ ] Split the initial matrix into observable behaviors. Record each upstream input, result, state transition, permission and test fixture.
- [ ] Distinguish upstream failures caused by Windows or absent integration services from actual behavioral discrepancies.
- [ ] Audit existing Magnitude adapters and unavailable adapter prerequisites before implementing overlapping capabilities.

## 2. First vertical slice: persistent persona selection

- [x] Trace the upstream persona store, selected chat state and prompt assembly. Record which settings affect behavior and which belong to other units.
- [x] Specify persona identity, editing, deletion, selection and the session snapshot used by follow-ups. Include effects of changing or deleting a persona during a run. Existing sessions and invocations using system_instructions retain their behavior.
- [x] Add failing tests through MCP for persistence, selection, stale identifiers, malformed inputs and preservation of explicit tool permissions.
- [x] Integrate persona instructions with AgentRunRequest within create_server. Keep model and tool authorization in their existing enforcement paths.
- [ ] Add working persona controls to MagnitudeChatPage and verify create, select, edit, delete and resume in the host app. Run the server suite, UI suite, typecheck, build and Astryx doctor.
- [ ] Run an actual loaded local model against a persona and prove that a saved conversation retains its effective instructions after restart. Link the result to the corresponding matrix rows.

> Completion notes: see `docs/locally-uncensored/migration.md` for source anchors and observed test/live evidence. Actual host-app interaction remains explicitly open; do not treat this section's former host-verification wording as evidence that the interactive host was exercised.

## 3. Shared permissions, tool registry and changes

- [ ] Trace all execution routes, including direct calls, workflow steps, SDK tools and children. Design one policy decision contract at actual invocation. Verify denial and no side effects for every route before enabling additional tools.
- [ ] Add approval/cancellation and a minimal durable audit trail through that contract. Test equivalent denial from CLI, MCP and UI. Preserve existing SDK mode caps and inherited restrictions.
- [ ] Add workspace change review only after verifying preview, apply and rollback against tampered or stale content and concurrent workspace edits. Exercise conflict recovery.

> Status: pending verification. Do not infer completion from existing mode/tool-cap APIs; map every invocation route first.

## 4. Agent execution, coding, delegation and memory

- [ ] Map capabilities already present in Reliability Core and confirm them with real fan-out and concurrency traces. Add child model choice, role configuration or checkpoint behavior only against identified gaps and policy limits.
- [ ] Specify coding Ask/Plan/Implement behavior through existing SDK/coding modes. Verify workspace restrictions, model calls, test output and attribution.
- [x] Specify explicit workspace memory with source labels, CRUD, literal/ranked retrieval, prompt-context attachment and workspace isolation; see migration report. Semantic retrieval, automatic extraction and full-context control remain open.

> This marks only the explicit-memory slice complete, not semantic memory or the whole agent capability family.

## 5. Configurable workflows

- [ ] Start with explicit caller opt-in for creating and running workflows. Reuse run scheduling and runtime policy. Share budget and cancellation between nested runs.
- [ ] Implement and verify writable definitions, prompt steps, then deterministic branches and bounded loops. Reject invalid control-flow targets before execution.
- [ ] Add tool steps, approvals, input and memory operations only after their dependencies are live. Verify errors, cancellation, terminal state and recovery exactly once at the workflow public entry point.
- [ ] Add editor, execution progress, persisted checkpoints where required, and real-device verification.

## 6. Search, models and multimodal capabilities

- [ ] Implement each observed search provider using its verified contract. Normalize outputs, distinguish no results from unavailable service, and verify fallback and credential handling.
- [ ] Preserve Magnitude model discovery, load control and scheduling. Evaluate alternate provider seams against observed capabilities and real model runs.
- [ ] Trace attachments, vision, image and video generation and voice through actual provider requests and artifact handling. Port and verify each pipeline and status UI independently.
- [ ] Evaluate residual native and mobile surfaces against the same behavior and dependency inventory.

## 7. Chat export selection correction (audit follow-up)

- [x] Exercise the production `CheckboxList` update helper with duplicate/cap/removed IDs.
- [x] Keep all eligible sessions visible and selectable; cap chosen IDs at 100. Verify a session after the 100th becomes selectable after a slot is freed.
- [x] Return explicit `success` / `failed` from bulk export (because `McpUiDownloadFileResult` only exposes `isError?: boolean` and cannot distinguish user cancellation from host error); close the dialog only on success and retain selection for retry otherwise.
- [x] Share download/preview delivery between single and bundle exports.
- [x] Run full UI tests (76 passed), typecheck, bundle build, Astryx doctor (25 pass, 0 warn, 0 fail), `git diff --check`, and Python pytest with `--basetemp` (387 passed, 10 skipped); interactive host path remains open.

## Migration loop and exit criteria

For one observable behavior at a time, collect upstream evidence, make the smallest compatible change, rerun the public-path checks and record the result. A failed assertion becomes evidence for a correction. Stop each iteration when behavior is verified, a dependency or authorization blocks it, or a proposed change risks a regression that needs a design decision. Run independent review before final validation. Keep code provenance and a revert path for every implementation. Only claim parity for rows with real execution evidence.
