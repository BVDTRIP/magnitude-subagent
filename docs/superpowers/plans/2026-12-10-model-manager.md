# Model Manager Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans for the tasks below.

**Goal:** Expose the original Magnitude model catalog, readiness, serving capabilities and resource assessment to MCP and Magnitude Chat.
**Architecture:** Extend MagnitudeClient's existing catalog; preserve model identity and existing load operation. CLI and HTTP metadata are kept separate, with no inferred capabilities or benchmark claims. No new provider or runtime.
**Spec:** Harness feature-transfer V3, model handling; baseline 8a602d0 (main merge b0558e6 has identical baseline files).
**Source evidence:** Actual Magnitude CLI models list --json and GET /models were read on Windows; CLI servingState.metadata, capabilities, assessment.served/memory/residency and HTTP context_length, supported_parameters, top_provider.max_completion_tokens were observed. LU model registry and Jan context provenance previously traced.

## Task 1 — Native catalog
- [x] RED: test exact-ID HTTP/CLI join, max vs served context, unavailable acquisition, declared false vs absent, malformed metadata, no capability inference, nested cache isolation, CLI Ready absent from HTTP never active.
- [x] Implement in magnitude_client.py and a focused model metadata module. Preserve existing bare HTTP fallback and public status keys. Normalize optional fields only from observed schema; do not return raw config or credentials. CLI Ready + HTTP-listed required for locally active models.
- [x] GREEN: focused tests, entire backend suite and doctor.

## Task 2 — UI model details
- [x] RED: test metadata labels, unknown/malformed handling, available load actions and estimates vs measured capability.
- [x] Implement ModelCatalogPanel using existing status payload, model load operation and Astryx components. Catalog refresh must call existing status refresh; stale data must be marked unavailable after error. No download or automatic load.
- [x] GREEN: UI tests, typecheck, rebuild HTML, Astryx doctor. Preserve generated bundle. Check diff and commit.

## Follow-up — Model assignment
SDK 0.1.24 exposes SubagentConfig.model (same endpoint), but all local models were Unloaded during inspection. Role-specific model routing must validate actual Ready + HTTP availability before execution and resume, never load a second model implicitly. Do not claim live multi-model compatibility without a real bounded test. Sampling controls remain pending actual SDK support.

Rollback: revert focused commit; no new dependencies or installed plugin modification.

## Execution evidence
RED: 3 backend tests failed on absent metadata and false Ready detection; UI test module absent before implementation. GREEN: 310 backend passed, 7 unchanged skipped; 67 frontend passed; typecheck/build successful after correcting unsupported Astryx Text size; Astryx doctor 27 pass, 1 pre-existing warning in IntegrationsPanel, 0 fail; offline doctor successful. Read-only actual CLI/HTTP catalog returned 7 entries, 6 listed by HTTP and Unloaded, 1 Unavailable, 0 Ready; no model load or generation. No browser interaction test. No new dependencies or global config changes.
