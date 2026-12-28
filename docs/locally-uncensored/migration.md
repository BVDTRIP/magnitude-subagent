# Locally Uncensored capability migration

## Revisions and license decision

- Source: `PurpleDoubleD/locally-uncensored` at `4e7bcf137af45132838fc7f8c45cb3e6714ea55e`. Its package manifest declares AGPL-3.0-only.
- Destination: `BVDTRIP/magnitude-subagent` at `9606901d1f6a07107f82a497e87f913583d9b333`. Its root license is MIT. Main includes the Reliability Core publication (PR #22); earlier worktrees are retained.
- ADR 001: preserve the MIT distribution of Magnitude. Use behavior-level specifications and native implementations for AGPL-covered capabilities. Reuse a source component only after identifying an applicable compatible license or separate permission and documenting its notices. Preserve existing MIT and third-party notices. Direct incorporation of AGPL-covered code into a combined distribution would require a separate licensing decision under AGPL §§5–6 and assessment of §13 for network interaction.
- ADR 002 (proposed): use the existing Magnitude AgentRunner, task manager, session persistence, MCP entry points and local model client as integration seams. Compare internal orchestration with a separate worker only where isolation or an existing external engine requires it.

## Architecture comparison

Locally Uncensored uses React/TypeScript with a Tauri/Rust desktop host and a separate mobile surface. Tool dispatch is implemented in `src/api/agents/tool-executor.ts`. ExecutorRuntime is an injected interface, and executeParallel is an execution entry point. The registry class lives in `src/api/mcp/tool-registry.ts`. WorkflowEngine in `src/lib/workflow-engine.ts` has a distinct lifecycle and calls into tool approval. `src/types/agent-workflows.ts` describes six step types and marks persisted execution-history types as removed.

Magnitude exposes a Python MCP server and CLI, with a bundled React chat surface. AgentRunRequest configures the SDK run, including model, mode, tool availability and budgets. SessionStore persists conversations. Existing MCP Agent Review workflow is a dedicated adapter and worker. It is an overlap to preserve when evaluating a configurable workflow engine.

## Initial capability migration matrix

The rows below are coarse capability families, not a complete observable-behavior inventory or evidence of parity. Destination state reflects available implementation evidence; detailed per-behavior verification remains open.

| ID | Behavior family | Upstream source anchor | Destination state and evidence | Gap and next check |
|---|---|---|---|---|
| RT-01 | Tool execution and parallel dispatch | src/api/agents/tool-executor.ts | PARTIALLY_IMPLEMENTED via agent_runner.py and SDK | Ordering, limits, timeout, cancellation, typed errors. |
| RT-02 | Compaction and checkpoints | src/lib/context-compaction.ts, src/lib/agent-core/checkpoints.ts | PARTIALLY_IMPLEMENTED via SessionStore | Restart and resume with tool history preserved. |
| AG-01 | Roles and recursive delegation | src/lib/agent-core, src/api/agents | PARTIALLY_IMPLEMENTED via agent_runner.py | Role choices, child model, budgets and parent policy. |
| PE-01 | Tool approval and permission policy | src/lib/agent-approval-policy.ts, src/lib/approval-queue.ts | PARTIALLY_IMPLEMENTED via mode and tool caps | No side effect before approval; verify no privilege escalation. |
| PR-01 | Editable persona profiles | src/components/personas/PersonaPanel.tsx, src/lib/chat-persona.ts | PARTIALLY_IMPLEMENTED via MCP/UI; persistence tests recorded below | Host interaction and live parity remain open. |
| ME-01 | Memory persistence and retrieval | src/stores/memoryStore.ts, src/lib/memory-retrieval.ts | PARTIALLY_IMPLEMENTED via explicit workspace memory MCP/UI | Semantic retrieval, provenance and automatic recall remain open. |
| CH-01 | Proposed workspace changes | src/types/staged-changes.ts, src/lib/diff.ts | PARTIALLY_IMPLEMENTED via repository ast preview | Review, apply, conflict handling and rollback. |
| WF-01 | Configurable agent workflows | src/types/agent-workflows.ts, src/lib/workflow-engine.ts | ANALYZED; upstream inventory only | No executable equivalent verified. |
| CO-01 | Workspace coding tools | src/api/agents, src-tauri/src/commands | PARTIALLY_IMPLEMENTED via coding/readonly modes | Compare Ask/Plan/Implement, tools and review path. |
| SE-01 | Search provider configuration | src/lib/search-providers.ts, src/lib/search-key-vault.ts | ANALYZED; external MCP overlap unverified | Provider schemas, credential storage, fallback. |
| MC-01 | Tool registry and MCP | src/api/mcp/tool-registry.ts | PARTIALLY_IMPLEMENTED via harness profiles and SDK | Discovery, collisions, schema, policy, cancellation. |
| MO-01 | Models and inference | src/api/providers, src/stores/providerStore.ts | PARTIALLY_IMPLEMENTED via model client/catalog | Model lifecycle, selection and capability parity. |
| MM-01 | Media generation and assets | src/stores/generationStore.ts, src/api/dynamic-workflow.ts | ANALYZED; destination coverage incomplete | Job lifecycle, assets, cancellation, reproducibility. |
| UI-01 | Interactive configuration and run monitoring | src/components, src/stores | PARTIALLY_IMPLEMENTED via ui-src/src | Verify controls through real MCP path and host. |
| RS-01 | Mobile, voice, cloud and import/export surfaces | src/mobile, src/api/cloud, src/lib/voice | PARTIALLY_IMPLEMENTED; transcript import/export only | Remote/mobile/voice/backup behaviors unverified. |

**Status vocabulary:** `NOT_ANALYZED`, `ANALYZED`, `ALREADY_SUPPORTED`, `PARTIALLY_IMPLEMENTED`, `IMPLEMENTED`, `UNIT_VERIFIED`, `INTEGRATION_VERIFIED`, `LIVE_VERIFIED`, `PARITY_VERIFIED`, `BLOCKED`, `NOT_APPLICABLE`. These statuses apply per behavior; a family summary cannot be treated as its child behaviors' verification. Detailed row-level inventory is not complete, so no migration progress percentage is defensible.

## Baseline and evidence

- Magnitude Python on Windows: latest run with a dedicated `--basetemp` passed 387 tests with 10 skipped (`-W error`). Offline doctor returned ok. UI Vitest passed 76 tests, TypeScript typecheck exited zero, Vite build completed, and Astryx doctor reported 25 passes, 0 warnings, 0 failures.
- Upstream JS test baseline started from the checked-in lockfile. Failures appeared in MCP sandbox and other Windows checks; capture the final suite totals before treating it as comparable. Native and mobile E2E and real-model checks remain open.
- REA upstream CLI 6.10.1 inspected the release v3.1.6 Windows setup executable. SHA-256 matched the published sums, `2560c6394cff484b868f80575ef8d3c1e1f42a0ec83e2155a6613b8fe4a404a2`. Evidence `ev_9891fcce5d36e7ceca7a8e48dd4a618c511293e400d73e711fa4ed26867b3ef4` covers the root PE only. Child inventory and runtime behavior are open.
- Graphify covers the destination base (1,017 nodes, 2,623 edges). It resolves SessionStore to agent_runner.py. The promoted Graphify connection does not index upstream. GitNexus local ingestion was started for upstream.
- Context7 resolved the official MCP Python SDK and retrieved discovery and invocation contracts. Match examples to the lockfile before any API change.
- Loopy provenance as an official REA companion remains unverified. Magnitude MCP responded to status, with zero loaded models.

## Verification and rollback

Record source and destination commits, model digest, cache state, hardware, provider and timing basis for any comparison. Verify each feature through the normal public entry point and include negative cases. Test doubles belong in unit and contract checks. Real-model and end-to-end gates require observable execution. Retain the prior data schema until backward compatibility is verified and track changes by local commit. Reverting an implementation commit is insufficient for irreversible data changes, so each data migration needs a tested backup and restore path.

The status in this report is evidence for specific slices; new export code and licensing changes have been applied. Functional parity and benchmark gains are not established.

## Added evidence

- Source-focused Vitest run across WorkflowEngine, tool executor and ToolRegistry suites: 12 files and 116 tests passed on Windows.
- REA source snapshot reconstructed the three targeted modules with zero parser failures. Parent evidence `ev_59bb4a3b591c165aef9d91eda9e8cf3a54b9e5eb9577862ae040a1c68fa0dc00` is static with partial semantic coverage. It used tracked bytes from the pinned source revision after the active GitNexus database lock blocked analysis of the whole checkout.
- GitNexus indexed 86,472 nodes and 230,724 edges. Its exact WorkflowEngine result identifies two callers, executeRunWorkflow in src/api/mcp/builtin-tools.ts and useAgentChat.sendAgentMessage in src/hooks/useAgentChat.ts. Graph limits include a 512 KB file cap that skipped the Rust engine command file, dropped entry-point candidates and incomplete cross-language resolution.
- Loopy's upstream skill is published by Forward Future. Its bounded execution model is reflected in the plan's migration loop. An official relationship to REA has not been established.
- The upstream npm environment is isolated to the source checkout. The migration worktree has a frozen local uv environment. No project lockfile changes were needed.

## Source inventory expansion

| ID | Observable behavior | Source anchors | Evidence and remaining checks |
|---|---|---|---|
| MM-02 | Attach images, resolve original and preview, restrict context size | src/lib/chat-attachments.ts, src/lib/chat-attachment-input.ts | Static source; verify image handoff on vision and text models |
| MM-03 | Estimate and submit local generation from studio intent | src/lib/render/create-studio.ts, src/api/dynamic-workflow.ts, src/api/comfyui.ts | Static source; verify installed nodes, job output and cancellation |
| MM-04 | Track hosted generation, credits and recovery into gallery | src/lib/create/bridge/cloud-jobs.ts, src/lib/render/cloud-jobs.ts, src/lib/pending-cloud-jobs.ts | Static source; account and provider prerequisites unverified |
| MM-05 | Turn-taking, microphone controls, interruption and voice approvals | src/api/voice-session.ts, src/api/voice-loop.ts, src-tauri/src/lib.rs | Static source; native host, audio devices and voice subprocess unverified |
| MM-06 | Generate media via MLX and perform local postprocessing | src-tauri/src/commands/media_cmds.rs | Static source; platform and accelerator requirements to verify |
| MM-07 | Character training with progress and cancellation | src-tauri/src/commands/mlx_train.rs, src-tauri/src/commands/trainer.rs | Static source; platform-specific MLX and CUDA runtime requirements |
| RS-02 | Index documents, retrieve ranked passages and back up indexed chunks | src/api/rag.ts, src/lib/rag-backup.ts | Static source; compare extraction limits, retrieval ranking and hardened file handling |
| RS-03 | Discover and download models, including pause/resume and cleanup | src/api/discover.ts | Static source; verify provider contracts, data integrity and recovery |
| RS-04 | Export/import conversations and create secret-redacted state backups | src/lib/chat-export.ts, src/lib/chat-import.ts, src/lib/store-backup.ts | Static source; verify data ownership, deduplication and attachments |
| RS-05 | Recover generated items and inspect or trash local assets | src-tauri/src/commands/gallery_files.rs | Static source; verify metadata and platform file behavior |
| RS-06 | Pair mobile clients and manage access to remote sessions | src/mobile/boot/index.tsx, src/mobile/screens/remote, src-tauri/src/lib.rs | Static source; verify two-device setup, job ownership and revocation |
| RS-07 | Configure accelerator roles, storage paths, system health and updates | src-tauri/src/commands/gpu_roles.rs, runtime_folder.rs, health.rs, app_update.rs | Static source; platform and installation settings require live verification |

These source anchors were returned by an independent read-only review and are leads for end-to-end migration specifications. Destination equivalence remains unclassified for these rows.

## Baselines reconciled

- Full upstream JS suite on the pinned checkout: 28,828 passed, 38 failed and 210 skipped across 2,526 files. Failures include MCP sandbox assertions and timeouts in source-scanning tests. Test failures remain untriaged. The focused 116-test result is independent of the full baseline.
- Git tag v3.1.6 resolves to `5897b44c7e04398f7fc65f9fabac4f63845b3176`, an ancestor of the pinned source checkout. The tracked diff includes 315 files. Shipped binary evidence and source-tree evidence therefore apply to different revisions.
- REA verified the structure of the published NSIS ZIP after its SHA-256 matched the release manifest. Evidence `ev_349c4a59d7a37018e924b5bb3d7893c385313d032b0d16e55d1679f2d1352890` inventories the ZIP and its enclosed installer as distinct nodes. No installer was executed.

## Built-in personas in Magnitude

`magnitude_list_personas` lists the available profiles. Pass one of its IDs as
`persona_id` to `magnitude_invoke_subagent` for a new conversation. For example,
use `{"prompt":"Explain rainfall.","mode":"chat","persona_id":"explainer"}`.
Caller-supplied system instructions are appended when present. The existing
session metadata stores the effective instructions used for follow-up turns.
Each run still uses its explicitly requested mode, permissions and model.

PR-01 is IMPLEMENTED for built-in MCP selection. The profiles are original
Magnitude text. The upstream behavior reference is
`src/lib/chat-persona.ts` at the pinned source revision. Upstream resolves
a current editable persona by ID with a stored-prompt fallback when deleted.
Magnitude currently snapshots the effective instructions when starting a session.
Editable profiles, model association, GUI selection and live equivalence are
open. For code rollback, revert the built-in persona commit. Existing session
metadata does not require conversion.

The chat now offers the same built-in catalog in the new-chat header. The
default choice omits persona_id; a selected profile is sent only on the initial
invocation. Sending a follow-up continues the existing session. The catalog
parity is covered by the server test and the bundled UI has been rebuilt.
Host interaction and real-model verification are still open.

Custom personas are persistent in the session root's local SQLite database.
Use `magnitude_save_persona` with `name`, `instructions` and an optional
`model`. Supply the returned `persona.id` as `persona_id` to replace the
profile or to call `magnitude_delete_persona`. The chat selector refreshes
from the same catalog. An explicit invocation model takes precedence over a
persona's preferred model. Selecting a persona inherits the caller's existing
model loading and permission policy.

Backend CRUD, catalog selection, persistence across server instances, and
model precedence have contract test coverage. The graphical editor and
real-model checks remain open. The SQLite schema is independent of session
metadata, so reverting this implementation leaves existing profile data
available for a future reinstall.

The new-chat header now creates custom profiles through **New persona** and
edits the selected custom profile through **Edit persona**. Delete requires
confirmation. A failed MCP mutation keeps the editor open with its input.
Existing conversations retain the effective instructions saved when they began.
The editor passed typecheck and the bundled UI build. Interactive verification
in the MCP host and inference with a local model remain open.

### Live persona smoke

Run `uv --directory server run python scripts/smoke_persona_live.py` with
a local Magnitude model already loaded. The script uses a temporary session
root and recreates the MCP server between turns. At 731692f, Qwen3.5 4B
returned the exact original profile marker on both turns after the profile
was edited and deleted. The same conversation retained two transcript entries.
This checks effective-instruction persistence for one real model. The MCP host
dialog and broader upstream persona behavior remain unverified.

## Explicit project memory

ME-01 is IMPLEMENTED for explicit project-scoped CRUD and literal retrieval.
The behavior references are upstream memoryStore and memory-retrieval. The
local implementation uses SQLite and does not reuse upstream AGPL code.
Call magnitude_save_project_memory with an existing absolute workspace,
title, content and a caller-supplied source description. Pass its memory_id
to update the entry. magnitude_search_project_memory accepts a literal,
case-insensitive query and a result limit of 1–20. An empty query lists recent
entries. magnitude_delete_project_memory also requires the workspace and ID.

Every operation uses the canonical workspace path. This prevents accidental
cross-project results or mutations through mismatched paths or IDs. It is
not an authentication boundary between callers of the same MCP server.
Nothing is injected into prompts automatically. Embedding-based retrieval,
extraction, GUI management and runtime verification remain open. The
database is separate from conversations and is preserved on code rollback.

### Optional memory context on model turns

Pass a nonblank `project_memory_query` to `magnitude_invoke_subagent` with
an absolute workspace, or to `magnitude_send_message` to query that session's
workspace. Magnitude attaches up to three ranked matches, each with a
provenance label and a content excerpt of at most 1,200 characters.
The context goes to the loopback model as reference data in the turn input.
The displayed prompt remains the original user text. The SDK trajectory can
retain the augmented input. Deleting a record removes it from future
searches and does not erase historical model inputs.

The MCP test covers opt-in, workspace scoping, bounds, and resume. In a live
readonly run, Qwen3.5 4B returned the exact fixture code supplied exclusively
through project memory. Embedding-based retrieval and automatic extraction remain open.

The chat's **Project memory** panel manages the same local MCP catalog. It
prefills the selected conversation's workspace when available, supports
literal search and source-labelled entries, and sends create, update and
confirmed delete operations to the existing workspace-scoped endpoints.
The editor operates independently of model runs. UI typecheck, unit suite
and build passed. Interactive verification in the actual MCP host remains
open, as does a chat control for attaching a search to a model turn.

For an existing conversation with a workspace, the chat composer accepts an
optional search for the next message. Its query is cleared on submit or when
switching sessions. If the required model is unloaded, the model-mismatch
retry reuses that submission's query. Workspace selection and scope are still
enforced by the server. For a new chat, enter an absolute workspace path to enable memory for the
first message. The composer keeps chat mode and explicitly disables workspace
skill discovery. A live MCP invocation with these same arguments returned
the stored fixture code using Qwen3.5 4B. Interactive host verification of
the composer remains open.

### Ranked project-memory retrieval

Set search_mode to ranked on the MCP search to use up to 16 distinct
case-folded terms. Entries are ordered by term coverage, then title matches
and recency. Literal search remains the MCP default and the management
panel's search behavior. Model-turn memory queries use ranked retrieval.
The query and candidate rows remain workspace-scoped. This implementation
is lexical; upstream memory-retrieval.ts also uses a semantic signal.
In the local smoke run, Qwen3.5 4B retrieved the stored fixture answer with
the query terms in reverse order.

### Portable conversation transcript

`magnitude_export_conversation` exports completed user and assistant
messages from a saved conversation as versioned JSON or Markdown. The
result provides content, MIME type and a suggested filename. It omits
tool logs, system instructions, workspace configuration and SDK
trajectories. A running conversation returns a busy error and unreadable
transcripts return a corruption error. The source behavior reference is
`src/lib/chat-export.ts` at the pinned upstream revision. Magnitude uses
its own text transcript schema. Upstream asset serialization, bulk export,
UI download and import remain open.

The chat header now exports the selected saved session in either format.
Hosts advertising the MCP Apps downloadFile capability receive the text
resource through ui/download-file. Other hosts open a read-only transcript
preview for manual copying. Download cancellation or denial is surfaced in
the chat. UI typecheck, unit suite, build and Astryx doctor passed. Interactive
download and preview verification in a host remain open.

### Import a portable transcript

`magnitude_import_conversation` accepts a Magnitude v1 JSON export. Imported
messages receive a new local conversation ID and appear in the session list
in archive mode. They can be viewed and exported. The server rejects attempts
to resume them as SDK trajectories, and ignores any runtime configuration
or identifiers supplied in the import. The integration test covers
import, re-export, invalid roles and rejection of resume. Other export
formats, upstream bundles, bulk import and the import UI remain open.

The chat header's **Import** control accepts one local Magnitude JSON file
and opens the resulting archived conversation. The archive view renders
only the message roles present in the file and disables the live composer.
The import dialog reports server validation errors without dropping the
selected file. UI typecheck, unit suite, build and Astryx doctor passed.
Actual host file-picker interaction remains unverified.

The same importer now accepts Locally Uncensored's single-chat JSON,
arrays of conversations, and chat-export v1 bundles from desktop or mobile.
The shape was checked against exportAsJSON and serializeAllConversations
in src/lib/chat-export.ts. All conversations are validated before saving.
It retains titles in archive metadata and imports user/assistant text in
order. It ignores tool/system records and media, and does not read app store
backups. Every imported archive uses a fresh Magnitude ID. The chat opens
the first conversation and lists the others as archive sessions.

### Magnitude bundle export

`magnitude_export_conversations` creates a versioned JSON bundle for up to
100 explicitly selected conversation IDs. It retains order, archive titles
and text messages. If a conversation fails validation or the result exceeds
the import size limit, it returns an error without a partial bundle.
`magnitude_import_conversation` and the existing import dialog accept the
same format. The MCP test exports two sessions, imports the result under fresh
IDs and verifies titles, order and text. The chat exposes every eligible session in its selection list; its tested production selection update caps chosen IDs at 100. Single-transcript and bundle export share host-download/text-preview delivery. Because `McpUiDownloadFileResult` only exposes `isError?: boolean` and does not distinguish user cancellation from host denial or I/O error, `isError: true` maps to `failed` rather than an unproven `cancelled` state. Failed operations retain the dialog and selection for retry; success closes it. Unit coverage includes 125 visible session IDs, selecting the 125th after making room, and `classifyDownloadFileOutcome`. Typecheck/build evidence is recorded above; interactive export/import host verification remains open.

## REA static audit of completed slices

- **Full-codebase REA Evidence (2,018 production JS/TS/TSX files, 0 parse failures, 1,803,869 AST nodes, 49,187 findings across 7 partitions):**
  - `src/stores` (77 files, 0 fail): `ev_968698f4752e8c793269bac5d73167197c9b1684a43533a6719b58d79aa93f56`
  - `src/api` (180 files, 0 fail): `ev_f065f47792b74cc2182654fd05ee8f37d3fada7d9fc6cf7305cf4debb2fb0672`
  - `src/hooks` (58 files, 0 fail): `ev_a1f24cdce76b47bbf038f8fe2d51842756377bc2d7870c193b7c886a388e1882`
  - `src/types` (17 files, 0 fail): `ev_694852a51f143ed0ccfd8ab5d1b4ea42c87efc34e9fe22ac865060ce9f580cb2`
  - `src/lib` (728 files, 0 fail): `ev_f0105c6af0a34e0795e76d891e0612c59a1244f690e3f728def102d35df0240a`
  - `src/components` (425 files, 0 fail): `ev_697432bd6156f70a5fb4e36af2fb11276e4f4d18e3fb796b1b459e8ff5893922`
  - `src/mobile` (533 files, 0 fail, `NOT_APPLICABLE` for Magnitude): `ev_53dc54bc414cf11cd2b920146b0cd3ab8b75fc8fd5a126a5bedc7bd12e3a929b`
  - *(Native Tauri Rust host `src-tauri/src/`, 229 files: `NOT_APPLICABLE` for Magnitude's Python MCP server.)*
- **Focused 6-module REA Evidence:** `ev_00679b2d6218764312acb1ab507450c5d2ec987052e78cd626bb31719ce7c3e0` (root SHA-256 `cd6de4e44a5e2d2f7508551c451b73efcde806c6fdd590c8e19378b50d5b350a`, 6 upstream modules, 0 parse failures).
- **Implemented & unit-verified slices:**
  - **Import deduplication (RS-04):** `transcript_fingerprint` + `SessionStore.find_session_by_fingerprint` + `skipped_duplicates` in `magnitude_import_conversation`.
  - **Live persona fallback (PR-01):** `resolve_persona_instructions` wired into `magnitude_send_message` with `"live" | "fallback" | "none"` resolution.
  - **Policy & audit trail (PE-01):** `evaluate_tool_policy`, `resolve_permission_level` (`"allow" | "ask" | "deny"`), `PolicyAuditStore` wired into `run_agent_turn`, and `magnitude_list_policy_audit`.
- **Remaining open gaps:** Interactive `ask` approval queue, per-persona sampling presets, semantic memory retrieval, media/attachment export, and interactive MCP host / live-model parity.

## Wave 2 Consolidated Verification Matrix

| Capability | Upstream | Magnitude | Runtime | MCP | Astryx UI | Offline | Live | Parity | Residual Gaps |
|---|---|---|---|---|---|---|---|---|---|
| **Staged Changes (`CH-01`)** | Yes | Yes (`staged_changes.py`) | Yes (atomic `os.replace`, symlink/reparse guard, `PolicyAuditStore`) | Yes (`stage`, `list`, `apply`, `discard`) | Yes (`WorkspacePanel.tsx`) | Yes (425 pass) | No | Partial | Interactive host click-through; rollback UI |
| **Personas Sampling (`PR-01`)** | Yes | Yes (`personas.py`) | Partial (`complete_text` HTTP yes; `LocalHarness` SDK unsupported) | Yes (`save`, `list`, `delete`) | Yes (`PersonaEditor.tsx`) | Yes | No | Partial | `LocalOpenAIAgentConfig` SDK does not accept `temperature`/`top_p` |
| **Project Memory (`ME-01`)** | Yes | Yes (`project_memory.py`) | Yes (TF-IDF + `source_conversation_id`) | Yes (`save`, `search`, `delete`) | Yes (`ProjectMemoryPanel.tsx`) | Yes | No | Partial | Semantic/embedding retrieval; automatic extraction |
| **Workflow Presets (`WF-01`)** | Yes | Yes (`workflow_presets.py`) | Yes (`agent`, `deepagents`, `mcp_agent`) | Yes (`save`, `list`, `delete`, `run`) | Yes (`WorkspacePanel.tsx`) | Yes | Yes (fixture `deepagents`+`mcp_agent` 5/5) | Partial | Multi-step DAG/condition/loop editor |
| **Import Deduplication (`RS-04`)** | Yes | Yes (`session_export.py`) | Yes (`transcript_fingerprint` + `SessionStore`) | Yes (`magnitude_import_conversation`) | Yes (`TranscriptImportDialog.tsx`) | Yes | No | Partial | Media/attachment serialization; interactive host |
| **Policy & Audit (`PE-01`)** | Yes | Yes (`policy_audit.py`) | Yes (`run_agent_turn` + `allow`/`ask`/`deny`) | Yes (`magnitude_list_policy_audit`) | No | Yes | No | Partial | Interactive `ask` approval queue |

## Locally Uncensored v3.1.9 Binary REA Evidence & Phase B Behavior Specs

### Deployed binary evidence (read-only REA inspection)

- **Artifact:** `C:\Program Files\Locally Uncensored\locally-uncensored.exe` (`31,049,216` bytes, SHA-256 `ba0a0c9e5803c271f574382ab8529f233f8f32bf884dca2dfcccbb5f4b5c1314`).
- **PE hardening evidence:** `ev_3390c9ef91b4181c08d9c579e5b5138c6a989ad0d7768444781aa073a34dda72` (`rea__inspect_binary_hardening`: PE x86_64, `ASLR`, `HIGH_ENTROPY_VA`, `NX`, and `CFG_INSTRUMENTED` enabled; no Authenticode signature; debug record present).
- **Rust metadata evidence:** `ev_18eb42ee89e6ac4a144e96d50eb176595ea3de645df5e76e8e2b30e7b126adf3` (`rea__inspect_rust_binary`: no `.dep-v0` auditable section; inferred `rustc` commit `48a229ceaefd4985c50990b14116b6d856af0985` at file offset `15946632`).
- **Source behavior reference revision:** `D:/workspace/locally-uncensored-superpowers` at `38b92f42c79b093913034257193fc0609168b797` (AGPL-3.0-only).
- **License boundary (ADR 001):** Zero AGPL-3.0 source code is copied into `magnitude-subagent` (MIT). Phase B modules are independent Python reimplementations specified solely from observable contracts and thresholds below.

### Phase B behavior-level MIT specification matrix (Tasks 7–10)

| Task | Magnitude target (MIT) | Upstream behavior anchor | Observed upstream constants / contract | Magnitude adaptation contract |
|---|---|---|---|---|
| **Task 7** | `server/src/magnitude_subagent/tool_error_hints.py` | `src/api/agents/error-hints.ts` (`explainError`) | Conservative tool/generic error matcher returning short plain-text recovery hint or `undefined`. | `explain_tool_error(tool_name, error_text) -> str \| None`: case-insensitive regex rules for file/shell/web/generic errors, plain-text hint <=30 tokens, returns `None` on blank/unmatched input. |
| **Task 7** | `server/src/magnitude_subagent/loop_guard.py` | `src/lib/agent-loop-guard.ts` (`LoopGuardVerdict`) | `CONSECUTIVE_HALT_AT=3`, `BATCH_WINDOW=6`, `WINDOW_HALT_REPEATS=3`, `READ_STEER_AT=3`, `READ_HALT_AT=5`, `NARRATION_HALT_AT=3`, `NARRATION_WINDOW_STEER_AT=3`, `NARRATION_WINDOW_HALT_AT=4`, `FAIL_STEER_AT=3`, `FAIL_HALT_AT=6`, `EXEC_FAIL_STEER_AT=3`, `EXEC_FAIL_HALT_AT=6`. | Pure `LoopGuard.observe_batch(...)` returning `ok` / `steer` / `halt`: consecutive identical batch steer 3 / halt 4; 6-batch pure-read cycle steer 3 / halt 4; repeated narration (>=12 chars) steer 3 / halt 4; failing rounds steer 3 / halt 6; per-executable normalized failure streak steer 3 / halt 6 (resets only on mutating success); mutation epoch resets read-only counters. |
| **Task 8** | `server/src/magnitude_subagent/repo_map.py` | `src/api/agents/repo-map.ts` (`renderRepoMapSection`) | `REPO_MAP_TTL_MS=60_000` cache; bounded markdown section of workspace hub files. | Pure-Python `build_repo_map(workspace, query, limit, max_files=2000, ttl_seconds=60.0)` with 512 KiB/file cap, excluded dirs (`.git`, `node_modules`, `.venv`, `dist`, `build`, `target`, `__pycache__`, `.pytest_cache`), inbound import ranking + query boost, and `render_repo_map_section(..., max_chars=2400)`. |
| **Task 8** | `server/src/magnitude_subagent/context_compaction.py` | `src/lib/context-compaction.ts` (`estimateTokens`, `compactMessages`) | `KEEP_RECENT=4`, `PINNED_TASK_MAX_CHARS=8000`, `COMPACT_TRIGGER_RATIO=1.15`, `COMPACT_TARGET_RATIO=0.7`, `MAX_SEND_MESSAGES=380`. | Script-aware `estimate_tokens(text)` (Latin, CJK, emoji/symbol weights) and `compact_turns(turns, keep_recent=4, max_chars=8000)` keeping recent turns verbatim and summarizing older turns strictly within `max_chars`. |
| **Task 9** | `server/src/magnitude_subagent/approval_queue.py` + `WorkspacePanel.tsx` | `src/lib/approval-queue.ts` (`enqueueApproval`, `answerApproval`, `listApprovals`) | Pending tool-call approval queue supporting explicit approve/deny answers (`desktop`/`phone` answerers) and queue draining on abort. | SQLite-backed `ApprovalQueueStore` with TTL expiration (`1..3600s`, default `300s`), fail-closed `expire_stale`, atomic single-decision `approve`/`deny`, `PolicyAuditStore` logging, MCP tools (`magnitude_list_pending_approvals`, `magnitude_decide_approval`), and Astryx `Approvals` tab. |
| **Task 10** | `agent_runner.py` (`SessionStore.fork_session`) | `src/lib/chat-forks.ts` (`forkFrom`, `copyConversation`) | Non-destructive conversation branching retaining parent history untouched. | `SessionStore.fork_session(conversation_id, up_to_turn)` creating archive-marked `fork-<hex>` session with `turns[:up_to_turn]`, `forked_from`, and `forked_at_turn`, validating safe IDs and bounds. |
| **Task 10** | `server/src/magnitude_subagent/search_providers.py` | `src/lib/search-providers.ts` (`SEARCH_PROVIDERS`, `normalizeSearchProvider`, `WEB_SEARCH_UNAVAILABLE`) | Normalized provider enum defaulting unknown IDs to `auto`; distinct unavailable vs. empty-results states. | `SEARCH_PROVIDER_IDS` (`auto`, `exa`, `you`, `searxng`, `duckduckgo`, `wikipedia`, `brave`, `tavily`), `normalize_provider`, `validate_searxng_url` reusing `validate_loopback_url`, `normalize_search_response` (`ok`/`no_results`/`unavailable`), zero hardcoded secrets. |

### Non-applicable exclusions (`NOT_APPLICABLE`)

- `src/mobile` (533 JS/TS files): mobile remote pairing/UI outside Magnitude's MCP plugin scope.
- `src-tauri/src/` (229 Rust files): native Tauri desktop windowing, updater, OS keyring, and tray host.
- ComfyUI / MLX / CUDA image/video generation pipelines, LoRA trainer, and voice audio loop pipelines.

## Locally Uncensored v3.1.9 REA Wave 4 Bundle Evidence & Behavior Specs

### Shipped JS bundle evidence (read-only REA inspection)

- **Artifact:** `D:\workspace\locally-uncensored-superpowers\dist\assets` (SHA-256 `3b09aed36a8523b77c07dd7a90b60007ac955842aa673993194bdf007a38cd7d`).
- **REA static graph evidence (`analyze_javascript_application`):**
  - Parent evidence: `ev_2fc5f7c47bfa803351c4a02fa6a3c447e0a0f43d0e6723fcd98d70465c677908` (`226/226` inventoried bundle files).
  - Summary view evidence: `ev_a0750d7f21ed9e829cfa043a924e1705351a62cb7f3538ab4b1fea08d348885b`.
  - Targeted static AST extraction chunks: `secret-paths-Cpj2kjca.js`, `workflows-CJzHzkW4.js`, `test-runner-UuaKOsGe.js`, and `shell-scope-C00P31HQ.js`.
- **Source behavior reference revision:** `D:/workspace/locally-uncensored-superpowers` at `38b92f42c79b093913034257193fc0609168b797` (AGPL-3.0-only).
- **License boundary (ADR 001):** Clean-room MIT attestation — zero AGPL-3.0 source code or bundle code is copied into `magnitude-subagent` (MIT). Wave 4 modules are independent Python and React/TypeScript implementations specified solely from observable contracts, behavior invariants, and numeric thresholds below.

### Wave 4 behavior-level MIT specification matrix (Tasks 2–8)

| Task / ID | Magnitude target (MIT) | Upstream bundle / behavior anchor | Observed contracts & numeric limits | Magnitude adaptation contract |
|---|---|---|---|---|
| **Task 2 (`PE-02`)** | `server/src/magnitude_subagent/secret_paths.py` + `policy_audit.py` | `secret-paths-Cpj2kjca.js`, `shell-scope-C00P31HQ.js` | Non-bypassable credential-path floor across modes (`~/.ssh`, `~/.aws`, `~/.gnupg`, `~/.kube/config`, `~/.docker/config.json`, `.netrc`, `.npmrc`, `.pypirc`, Hugging Face tokens, private keys, browser DBs, `.env` / `.env.<suffix>` excluding `.env.example`/`.sample`/`.template`/`.dist`/`.defaults`); recursive arg walk bounded to depth `5` and `200` string leaves. | `normalize_for_secrets`, `secret_path_reason`, `detect_secret_access`, and `redact_secret_lines` wired into `evaluate_tool_policy` returning `PolicyDecision("deny", "deny_secret_path", ...)` in all modes (`chat`, `readonly`, `coding`), while allowing `.env.example` et al. |
| **Task 3 (`CO-02`)** | `server/src/magnitude_subagent/project_rules.py` + `agent_runner.py` + `main.py` | Workspace instruction loading & prompt hygiene | `10 KiB` (`10240` UTF-8 bytes) per-file cap across `AGENTS.md` (fallback `CLAUDE.md`) and `.lurules`; hidden-Unicode stripping (`U+200B..U+200F`, `U+202A..U+202E`, `U+2060..U+2064`, `U+FEFF`, `U+E0000..U+E007F`) and injection-pattern warnings without mutating caller system instructions. | `load_workspace_rules`, `scan_project_text`, `render_workspace_rules_block` (fenced untrusted `<workspace_project_rules>` block, reparse/symlink rejection via `StagedChangeStore` helpers), opt-in initial-turn injection in `run_agent_turn` (`include_project_rules=True`), and `magnitude_inspect_project_rules`. |
| **Task 4 (`RS-08`)** | `server/src/magnitude_subagent/session_search.py` + `agent_runner.py` (`SessionStore.search_sessions`) + `main.py` | Cross-session transcript search | Stopword filtering (`len(term) > 2`, max `16` terms), `limit` clamped `1..10`, max `200` scanned sessions, `220`-char centered excerpt window (capped `<= 240` chars), title-weighted (`2x`) + phrase (`> 4` chars, `+3`) scoring with `updated_at DESC` tie-break. | `extract_query_terms`, `build_excerpt`, `rank_session_hits`, `SessionStore.search_sessions` excluding `exclude_conversation_id` and skipping corrupt transcripts, and `magnitude_search_sessions`. |
| **Task 5 (`CO-03`)** | `server/src/magnitude_subagent/test_runner_parser.py` + `main.py` | `test-runner-UuaKOsGe.js` | Multi-framework runner detection (`vitest`, `pytest`, `cargo`, `jest`, `node`), non-interactive `--no-color` commands, ANSI stripping, `512,000`-char input cap, `40` tail lines (`tail_lines=40`), non-zero `exit_code` forces `passed=False` even when `0` tests ran. | `detect_runner_from_files`, `command_for_runner`, `sniff_runner`, `parse_test_output`, and `magnitude_parse_test_output` returning structured counts, `failed_tests`, `output_tail`, and `summary`. |
| **Task 6 (`RT-02`)** | `server/src/magnitude_subagent/checkpoints.py` + `main.py` | Turn checkpoints & workspace rewind | `2,000,000`-byte (`MAX_CHECKPOINT_FILE_BYTES`) per-file snapshot cap, `64,000,000`-char (`MAX_TOTAL_CHECKPOINT_CHARS`) store retention cap, `1..100` `rel_paths` per checkpoint, `"unkept"` (`"too_big"` / `"binary"`) and `"missing"` tracking. | SQLite `CheckpointStore` (`create_checkpoint`, `list_checkpoints`, `rewind` with `dry_run`), symlink/reparse & secret-path guards, oldest-checkpoint pruning, `PolicyAuditStore` logging, and `magnitude_create_checkpoint` / `magnitude_list_checkpoints` / `magnitude_rewind_checkpoint`. |
| **Task 7 (`WF-01`)** | `server/src/magnitude_subagent/workflow_chains.py` + `main.py` | `workflows-CJzHzkW4.js` | Step types `prompt`, `tool`, `condition`, `loop`, `memory_save`; `1..50` steps per chain; single-pass `{{var}}` interpolation; deterministic safety caps: `100` loop iterations (`MAX_LOOP_ITERATIONS`), `500` total executed steps (`MAX_STEPS_EXECUTED`), `5` nested loop depth (`MAX_WORKFLOW_DEPTH`). | SQLite `WorkflowChainStore`, bounded `execute_workflow_chain` enforcing `evaluate_tool_policy` + `resolve_permission_level` before every `tool` step (`policy_denied` / `approval_required` fail closed with zero side effects), and `magnitude_save_workflow_chain` / `magnitude_list_workflow_chains` / `magnitude_delete_workflow_chain` / `magnitude_run_workflow_chain`. |
| **Task 8 (`UI-01`)** | `ui-src/src/components/WorkspacePanel.tsx` + `wave2Controls.test.ts` + `ui/chat.html` | Operator Checkpoints & Chains controls | Astryx `@astryxdesign/core` primitives (`0` doctor failures) for inspecting/rewinding workspace checkpoints (`dry_run` preview + `AlertDialog` confirmation) and running saved workflow chains with JSON variables. | `buildRewindCheckpointArgs`, `buildRunWorkflowChainArgs`, `Checkpoints` tab, and `Chains` runner inside `WorkspacePanel.tsx` preserving error banners across refreshes, bundled into LF-normalized `server/src/magnitude_subagent/ui/chat.html`. |
