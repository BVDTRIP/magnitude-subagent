# REA Wave 3 — Interactive Approval Queue, Semantic Memory & Search Seam Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver the next transferable capabilities after Wave 2 consolidation: interactive `ask` approval queue wired to `resolve_permission_level`, opt-in local embedding similarity for `ProjectMemory`, a normalized search-provider seam (`SE-01`), and live MCP host E2E verification.

**Architecture:** Build directly on `PolicyAuditStore` + `resolve_permission_level` (`policy_audit.py`), `ProjectMemory` (`project_memory.py`), and `WorkspacePanel.tsx` (Astryx UI). Preserve MIT license and zero AGPL code copying.

**Tech Stack:** Python 3.13, SQLite, FastMCP, React/TypeScript (Astryx UI), Pytest (`-W error`), Vitest.

**Spec:** `docs/locally-uncensored/migration.md` (Wave 2 Consolidated Verification Matrix + full-codebase REA Evidence).

## Global Constraints

- **MCP stdio invariant:** Zero writes to `stdout` in `server/src/magnitude_subagent/`.
- **Fail-closed approvals:** Any pending `ask` request that times out or is declined MUST deny execution with zero side effects and log to `PolicyAuditStore`.
- **No speculative vector DBs:** Semantic memory uses optional local OpenAI-compatible `/v1/embeddings` stored in SQLite blobs with automatic TF-IDF fallback when embeddings are unavailable.
- **Verification gate:** Full Python pytest (`-W error`), UI Vitest, TypeScript typecheck, Vite build, `astryx doctor`, `magnitude-subagent doctor --offline --json`, `git diff --check`.

---

### Task 1: Interactive `ask` Approval Queue (`PE-01`)
- Create `server/src/magnitude_subagent/approval_queue.py` (`ApprovalQueueStore`: `request`, `decide`, `list_pending`, fail-closed timeout).
- Expose MCP tools `magnitude_list_pending_approvals` and `magnitude_decide_approval`.
- Wire pending approvals into `WorkspacePanel.tsx` and test deny/approve/timeout paths.

### Task 2: Opt-In Local Embeddings Hybrid Retrieval (`ME-01`)
- Extend `project_memory.py` with optional `embedding BLOB` column (auto-migrated) and cosine similarity blended with TF-IDF when Magnitude `/v1/embeddings` is available, falling back cleanly to TF-IDF when offline.

### Task 3: Normalized Search Provider Seam (`SE-01`)
- Create `server/src/magnitude_subagent/search_providers.py` with normalized result schema (`title`, `url`, `snippet`, `provider`), explicit `unavailable` vs `no_results` distinction, and zero hardcoded credentials.

### Task 4: Live MCP Host Interactive Verification
- Exercise `chat.html` in Antigravity MCP host for: multi-export download/preview, import deduplication, Persona `temperature`/`top_p` editor, `ProjectMemoryPanel` provenance, and `WorkspacePanel` staged changes + workflow preset execution.
