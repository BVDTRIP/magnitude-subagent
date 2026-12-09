# Magnitude Subagent Astryx UI — Loopy Iterative Improvement Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:subagent-driven-development` (recommended — fresh implementation subagent + fresh reviewer per pass) or `superpowers:executing-plans` to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
>
> **Mandatory `/graphify-router` Propagation:** Every subagent spawned for any pass MUST run `graphify-router` contextualized to its pass before implementing (or after analysis if planning), load the routed `SKILL.md` files, and report which skills/plugins were applied.

**Goal:** Eliminate TypeScript, state-lifecycle, layout, and Astryx compliance bugs in the `magnitude-subagent` Chat UI (`ui-src/`) through a bounded, evidence-backed **Loopy** improvement loop where each iteration audits with Astryx tools, plans/refines the pass, delegates execution to a subagent, verifies against an observable gate, ratchets (keep or revert), and repeats until terminal completion.

**Architecture:** Treat `ui-src/` as a single-file Vite + React 19 + `@astryxdesign/core` MCP App bundled into `server/src/magnitude_subagent/ui/chat.html`. Extract pure state/payload logic into testable TypeScript modules alongside focused Astryx UI components so each Loopy pass is small, reversible, type-checked (`tsc --noEmit`), purity-checked (`astryx doctor --built .`), built (`vite build`), and verified with backend regression tests (`pytest -v -W error`).

**Tech Stack:** React 19, TypeScript 5.7, Vite 6 (`vite-plugin-singlefile`), `@astryxdesign/core` 0.7.19, `@astryxdesign/cli` 0.7.19, `@astryxdesign/theme-neutral` 0.7.19, `@modelcontextprotocol/ext-apps` 2.0.4, Vitest (for pure UI state tests), Python `uv` / `pytest` (server regression & doctor checks), Context7 MCP (for React/Vite/MCP Ext-Apps docs when needed).

**Spec / Baseline Audit:** Grounded in live baseline audit on commit `42a4bb3` (`main`):
- `npx tsc --noEmit` fails with 2 `TS2322` errors at `ui-src/src/MagnitudeChatPage.tsx:706,798` (`toAstryxToolCalls` widens `status` to `string`).
- `npx astryx doctor --built .` reports 3 warnings: `version-alignment` (`@astryxdesign/cli@0.7.17` vs `@astryxdesign/core@0.7.19`), `built-astryx-purity` (2 inline `style` findings at `MagnitudeChatPage.tsx:606,747`), and `cli-on-path`.
- Manual code + Astryx rubric (`is-my-code-good`) audit identified: 4s idle auto-sync hijacking "New Chat" (`selectedConversationId === null`), `sending` lock-up on null/unexpected tool payloads, transcript flash on completion, misused `Badge` for non-count text labels, narrow `aux_pane` header overflow, and live `Banner` vertical overflow when tool calls accumulate.

---

## Loopy Loop Design (Unpublished)

## Magnitude UI Astryx Improvement Loop

Status: Unpublished design

Iteratively audits, plans, fixes, and verifies one bounded bug class per pass in `magnitude-subagent/ui-src` using Astryx CLI diagnostics, subagent execution, and automated build/type/test gates, stopping on zero blockers/warnings, pass limit, or no measurable progress.

Prompt:
> Inspect `ui-src/` with `npx astryx doctor --built .`, `npx astryx docs is-my-code-good`, and `npx tsc --noEmit`. Pick one highest-priority UI bug class, write or refine a bounded `/writing-plans` task, delegate implementation to a subagent (with mandatory `/graphify-router` routing), then run typecheck, Astryx doctor, Vite build, and server `pytest -v -W error`. Keep only verified improvements; revert regressions with `git checkout --`. Record a Loopy Run Receipt and repeat until all gates pass with zero blockers, the user-set pass limit is reached, or two consecutive passes show no progress. Ask before destructive Git actions, dependency major upgrades, or PR merges.

### Loopy Execution Contract (6-Step Cycle & Terminal States)

Every iteration executes:
1. **Observe:** Run fresh baseline checks (`npx tsc --noEmit`, `npx astryx doctor --built .`, `npm test` once added, and `git status --short`).
2. **Choose:** Select the next highest-priority unchecked task (blocker → functional state bug → layout/purity → UX/accessibility polish).
3. **Act (Subagent):** Dispatch a fresh implementation subagent with the exact task spec, `Interfaces`, `Global Constraints`, and mandatory `graphify-router` directive.
4. **Verify:** Run the pass's exact observable acceptance gate (typecheck + Astryx doctor + unit tests + Vite single-file build + server pytest/doctor) and a fresh Astryx rubric review.
5. **Ratchet & Record:** Keep and commit only if all gates pass and measurable findings decrease; otherwise revert (`git checkout -- ui-src/ server/src/magnitude_subagent/ui/chat.html`) before stopping or adjusting. Append a **Loopy Run Receipt** entry.
6. **Repeat or Stop:** Continue to the next pass only while `passes_executed < user_pass_limit` and measurable progress continues. Terminal states:
   - `Success` — `tsc --noEmit` exits 0, `astryx doctor --built .` has 0 `fail` and 0 `version-alignment`/`built-astryx-purity` warnings, UI unit tests pass, `vite build` emits `server/src/magnitude_subagent/ui/chat.html`, and `uv --directory server run pytest -v -W error` + `magnitude-subagent doctor --offline --json` pass.
   - `Clean no-op` — all gates already pass before edits.
   - `Blocked` — missing tool, failed rollback, or unrecoverable environment error.
   - `Approval required` — reached an unapproved gated action (branch creation/push/PR, destructive delete, major upgrade).
   - `Exhausted` — finite pass boundary reached before all tasks completed.
   - `No progress` — consecutive passes produce zero reduction in findings or repeat a failed hypothesis.

---

## Global Constraints

- **Worktree / Branch Hygiene (`AGENTS.md` §4):** Do not commit directly to `main` without explicit user approval; work on a dedicated fix branch (e.g., `fix/ui-astryx-loopy`) or isolated git worktree (`superpowers:using-git-worktrees`). Never run `git reset --hard` or `git push --force`.
- **Single-File Bundle Invariant (`AGENTS.md` §2):** Every `ui-src/` change must rebuild `server/src/magnitude_subagent/ui/chat.html` via `npm --prefix ui-src run build` and never commit `ui-src/node_modules/`.
- **Astryx Purity Rules (`ui-src/AGENTS.md`):** No raw `<div>`/`<span>`, no hardcoded `#hex`/`px`, no inline `style={{...}}` where Astryx components/props/tokens exist, `Badge` for counts only, booleans start with `is`/`has`, buttons/badges/tabs take `label`, inputs take `value`/`onChange`. Always check props via `npx astryx component <Name>` before using a component.
- **Exact Astryx Version Pinning (`astryx/SKILL.md`):** `@astryxdesign/cli`, `@astryxdesign/core`, and `@astryxdesign/theme-neutral` must be pinned to the exact same version (no `^` or `~`).
- **Server & MCP Invariants (`AGENTS.md` §1-2):** Never break MCP stdio purity, single UI entrypoint (`magnitude_open_chat`), or existing server tests (`uv --directory server run pytest -v -W error` and `magnitude-subagent doctor --offline --json`).
- **Mandatory `/graphify-router` Subagent Propagation:** Every subagent prompt MUST include the exact conditional `graphify-router` protocol (implementation subagents route before editing; analysis/planning subagents route after analysis when drafting steps).

---

## Review Focus

1. **New Chat vs. 4s Idle Auto-Sync Race:** When a user clicks "New Chat" (`selectedConversationId = null`), the 4-second visibility interval MUST NOT overwrite the empty draft state by auto-selecting `sessions[0]`. (Pinned by unit test in Task 2.)
2. **Unexpected / Null Tool Payloads Locking Composer:** When `magnitude_send_message` or `magnitude_invoke_subagent` returns `null`, malformed JSON, or an unknown `status`, `sending` MUST reset to `false` and surface a dismissible error banner instead of permanently disabling the composer. (Pinned by unit test in Task 2.)
3. **Completion Transcript Flash:** When a delegated or chat turn finishes (`status === 'completed'`), the user prompt and assistant response MUST remain visible without flashing empty while `refreshSessions(true)` fetches the persisted transcript. (Pinned by unit test in Task 2.)
4. **Narrow Side-Pane (`aux_pane` ~360px) Header & Live Banner Overflow:** In a narrow Antigravity side panel, long model names, long session titles, and multi-call live `ChatToolCalls` MUST NOT push the composer off-screen or clip primary controls. (Pinned by layout refactor & checks in Task 3 & Task 4.)
5. **Astryx Strict Purity & Type Safety:** Zero `tsc --noEmit` errors and zero `built-astryx-purity` / `version-alignment` warnings from `npx astryx doctor --built .` after rebuilding `chat.html`. (Pinned by automated gate in Task 1, Task 3, and Task 5.)

---

## File Structure

- `ui-src/package.json` — Pin `@astryxdesign/cli` to `0.7.19`, add `typecheck`, `doctor`, and `test` scripts + `vitest` devDependency.
- `ui-src/src/chatState.ts` — Pure TypeScript types (`ToolCallItem`, `LiveProgress`, `Turn`, `SessionSummary`, `ChatLifecycleState`), `toAstryxToolCalls`, `extractResultPayload`, `shortModel`, `summarizeArgsTarget`, and pure state-transition functions for session sync, New Chat intent lock, send/complete/error/cancel handling.
- `ui-src/src/chatState.test.ts` — Deterministic Vitest unit tests covering all Review Focus state races and payload edge cases.
- `ui-src/src/components/ChatHeader.tsx` — Focused Astryx header component (`LayoutHeader`-compatible, responsive wrapping for narrow side pane, compliant non-Badge metadata display, delete confirmation trigger).
- `ui-src/src/components/LiveRunBanner.tsx` — Focused collapsible live execution status banner with bounded height so tool calls never push `ChatLayout` off-screen.
- `ui-src/src/MagnitudeChatPage.tsx` — Slim container orchestrating MCP `App` lifecycle, `Layout` + `ChatLayout` + `ChatMessageList` + `ChatComposer`, consuming `chatState.ts`, `ChatHeader`, and `LiveRunBanner`.
- `server/src/magnitude_subagent/ui/chat.html` — Rebuilt single-file bundle output from `npm --prefix ui-src run build`.

---

## Tasks (Bounded Loopy Passes)

### Task 1 (Pass 1): Align Astryx Tooling, Fix TS2322 Build Errors, and Establish Automated Gate

**Files:**
- Modify: `ui-src/package.json`
- Modify: `ui-src/src/MagnitudeChatPage.tsx:130-144`
- Rebuild: `server/src/magnitude_subagent/ui/chat.html`

**Interfaces:**
- Consumes: `@astryxdesign/core/Chat` (`ChatToolCallItem`, `ChatToolCallStatus`).
- Produces: `npm run typecheck`, `npm run doctor`, `npm run build` scripts in `ui-src/package.json`; typed `toAstryxToolCalls(calls: ToolCallItem[], defaultStatus?: 'complete' | 'running'): ChatToolCallItem[]`.

- [ ] **Step 1: Confirm baseline failures (Observe)**

Run inside `ui-src/`:
```powershell
npx tsc --noEmit
npx astryx doctor --built .
```
Expected: `tsc --noEmit` fails with 2 `TS2322` errors at lines 706 and 798; `astryx doctor --built .` reports `[warn] version-alignment` and `[warn] built-astryx-purity`.

- [ ] **Step 2: Align `@astryxdesign/cli` to `0.7.19` and add verification scripts**

In `ui-src/`:
1. Run `npm install -E @astryxdesign/cli@0.7.19` (exact pin matching `@astryxdesign/core@0.7.19` and `@astryxdesign/theme-neutral@0.7.19`).
2. Add `vitest` as a devDependency (`npm install -D vitest`) for pure TS state tests in Task 2.
3. Update `ui-src/package.json` `"scripts"` to include:
   - `"build": "vite build"`
   - `"typecheck": "tsc --noEmit"`
   - `"doctor": "astryx doctor --built ."`
   - `"test": "vitest run"`

- [ ] **Step 3: Fix `toAstryxToolCalls` return type in `ui-src/src/MagnitudeChatPage.tsx`**

Import `type ChatToolCallItem` (or narrow `status` to `'complete' | 'running' | 'error'`) from `@astryxdesign/core/Chat` so `toAstryxToolCalls` returns `ChatToolCallItem[]` with strictly typed `status: 'complete' | 'running' | 'error'`.

- [ ] **Step 4: Run Pass 1 verification gate**

Run:
```powershell
Push-Location "C:\Users\BVD\.gemini\config\plugins\magnitude-subagent\ui-src"
npm run typecheck
npm run doctor
npm run build
Pop-Location
```
Expected: `npm run typecheck` exits 0; `npm run doctor` has 0 `fail` and NO `version-alignment` warning; `npm run build` succeeds and updates `server/src/magnitude_subagent/ui/chat.html`.

- [ ] **Step 5: Commit Pass 1**

```powershell
git add ui-src/package.json ui-src/package-lock.json ui-src/src/MagnitudeChatPage.tsx server/src/magnitude_subagent/ui/chat.html
git commit -m "fix(ui): align astryx cli 0.7.19, fix ChatToolCalls TS2322, add check scripts"
```

---

### Task 2 (Pass 2): Extract Pure Chat State & Fix Lifecycle Race Conditions (TDD)

**Files:**
- Create: `ui-src/src/chatState.ts`
- Create: `ui-src/src/chatState.test.ts`
- Modify: `ui-src/src/MagnitudeChatPage.tsx`
- Rebuild: `server/src/magnitude_subagent/ui/chat.html`

**Interfaces:**
- Consumes: `ChatToolCallItem` from `@astryxdesign/core/Chat`.
- Produces (exported from `ui-src/src/chatState.ts`):
  - Types: `ToolCallItem`, `LiveProgress`, `Turn`, `InstalledModel`, `SessionSummary`, `MismatchRetryState`.
  - `shortModel(id: string | undefined | null): string`
  - `summarizeArgsTarget(args?: Record<string, unknown>): string`
  - `extractResultPayload(result: unknown): Record<string, any> | null`
  - `resolveTargetSessionId(opts: { keepSelected: boolean; isNewChatDraft: boolean; currentSelectedId: string | null; sessions: SessionSummary[] }): string | null`
  - `mergeCompletedTurn(prev: Turn[], turn: Turn): Turn[]`
  - `classifyToolPayloadOutcome(data: Record<string, any> | null): 'view' | 'running' | 'completed' | 'error' | 'unknown'`

- [ ] **Step 1: Write failing unit tests in `ui-src/src/chatState.test.ts`**

Include tests pinning Review Focus items 1, 2, and 3:
- `test('resolveTargetSessionId preserves null when user explicitly started a new chat')`: with `isNewChatDraft: true, keepSelected: true, currentSelectedId: null, sessions: [{ conversation_id: 'c1' }]`, returns `null` (never hijacks New Chat).
- `test('resolveTargetSessionId selects first session on initial load when not in new-chat mode')`: with `isNewChatDraft: false, keepSelected: false, currentSelectedId: null, sessions: [{ conversation_id: 'c1' }]`, returns `'c1'`.
- `test('resolveTargetSessionId falls back when previously selected session was deleted')`: with `isNewChatDraft: false, keepSelected: true, currentSelectedId: 'deleted-id', sessions: [{ conversation_id: 'c1' }]`, returns `'c1'`.
- `test('mergeCompletedTurn appends completed turn without wiping existing transcript')`: given 1 existing turn + 1 new completed turn, returns length 2 preserving both turns; deduplicates if last turn already has identical prompt+text.
- `test('classifyToolPayloadOutcome returns unknown for null or unrecognized status so composer unlocks')`: `null` → `'unknown'`, `{ status: 'weird' }` → `'unknown'`, `{ status: 'completed' }` → `'completed'`, `{ status: 'failed' }` → `'error'`.
- `test('extractResultPayload prefers structuredContent and falls back safely on malformed JSON text')`.

- [ ] **Step 2: Run test suite to verify failure**

Run inside `ui-src/`:
```powershell
npm test
```
Expected: FAIL because `ui-src/src/chatState.ts` does not exist yet.

- [ ] **Step 3: Implement `ui-src/src/chatState.ts`**

Implement the exact exported signatures and pure functions above without React/DOM dependencies so Vitest runs in milliseconds.

- [ ] **Step 4: Wire `chatState.ts` into `ui-src/src/MagnitudeChatPage.tsx`**

Fix all four lifecycle bugs in `MagnitudeChatPage.tsx`:
1. Track `isNewChatDraftRef` (set `true` on `handleNewChat`, set `false` when a session is selected or a new conversation is created) and use `resolveTargetSessionId(...)` inside `refreshSessions`.
2. In `applyPayload` (`status === 'completed'`), use `mergeCompletedTurn(prev, syntheticTurn)` and clear `pendingPrompt` only after merging (so the completed turn never flashes empty).
3. In `handleSendMessage`, if `classifyToolPayloadOutcome(data) === 'unknown'`, reset `setSending(false)` and display a clear error banner instead of leaving the composer permanently disabled.
4. In `handleCancelTask`, clear `pendingPrompt` and `mismatchRetry` on cancellation; in `handleDeleteSession`, also clear `mismatchRetry`.

- [ ] **Step 5: Run Pass 2 verification gate**

Run:
```powershell
Push-Location "C:\Users\BVD\.gemini\config\plugins\magnitude-subagent\ui-src"
npm test
npm run typecheck
npm run doctor
npm run build
Pop-Location
```
Expected: all Vitest tests PASS, `typecheck` exits 0, `build` succeeds.

- [ ] **Step 6: Commit Pass 2**

```powershell
git add ui-src/src/chatState.ts ui-src/src/chatState.test.ts ui-src/src/MagnitudeChatPage.tsx server/src/magnitude_subagent/ui/chat.html
git commit -m "fix(ui): fix new-chat auto-sync race, composer lockup, and completion flash"
```

---

### Task 3 (Pass 3): Astryx Layout, Purity (0 Warnings), and Narrow Side-Pane Architecture

**Files:**
- Create: `ui-src/src/components/ChatHeader.tsx`
- Create: `ui-src/src/components/LiveRunBanner.tsx`
- Modify: `ui-src/src/MagnitudeChatPage.tsx`
- Rebuild: `server/src/magnitude_subagent/ui/chat.html`

**Interfaces:**
- Consumes: Astryx `@astryxdesign/core/Layout` (`Layout`, `LayoutHeader`, `LayoutContent`, `HStack`, `VStack`), `@astryxdesign/core/Chat`, `@astryxdesign/core/Banner`, `@astryxdesign/core/DropdownMenu`, `@astryxdesign/core/Button`, `@astryxdesign/core/Icon`, `@astryxdesign/core/Text`, `@astryxdesign/core/Heading`, `@astryxdesign/core/Dialog` (or confirmation popover checked via `npx astryx component`).
- Produces:
  - `ChatHeader(props: ChatHeaderProps): JSX.Element`
  - `LiveRunBanner(props: LiveRunBannerProps): JSX.Element`

- [ ] **Step 1: Verify exact Astryx component APIs before editing**

Run inside `ui-src/`:
```powershell
npx astryx component Layout
npx astryx component LayoutHeader
npx astryx component LayoutContent
npx astryx component Dialog
npx astryx component Tag
```
Confirm exact prop names (`padding`, `gap`, `wrap`, `isFullBleed`, `isOpen`, `onOpenChange`, etc.) before writing JSX.

- [ ] **Step 2: Create `ui-src/src/components/ChatHeader.tsx`**

Move the top bar out of `MagnitudeChatPage.tsx` into `ChatHeader.tsx`:
- Eliminate misused `<Badge>` for non-count text labels (model name and `metaMode`): use `DropdownMenu` / `Tag` or `Text` with status indicator per `ui-src/AGENTS.md` (`Badge = counts only`; keep `Badge` only if rendering a numeric count such as turn count).
- Make header rows wrap cleanly (`HStack` with `wrap` or two compact rows: title+model row and session+actions row) so controls never clip at 360px `aux_pane` width.
- Add an Astryx `Dialog` confirmation before executing `onDeleteSession` so users cannot accidentally wipe a saved session with one click.

- [ ] **Step 3: Create `ui-src/src/components/LiveRunBanner.tsx`**

Move the running-task `Banner` into `LiveRunBanner.tsx`:
- Use `Banner` with `collapsible={{ defaultIsOpen: false }}` (when tool calls or preview text exist) so active tool logs stay accessible on demand without pushing `ChatLayout` and the composer off-screen in narrow panes.
- Keep `Cancel` action button in `endContent` and live phase/elapsed description always visible in the banner header.

- [ ] **Step 4: Replace raw inline `style={shellStyle}` and `style={chatAreaStyle}` in `MagnitudeChatPage.tsx`**

Refactor the root shell in `MagnitudeChatPage.tsx` to use Astryx `Layout` (`header={<LayoutHeader>...</LayoutHeader>}` and `content={<LayoutContent>...</LayoutContent>}` — verified in Step 1) and remove `shellStyle` and `chatAreaStyle` completely so `npx astryx doctor --built .` reports **0 `built-astryx-purity` warnings**.

- [ ] **Step 5: Run Pass 3 verification gate**

Run:
```powershell
Push-Location "C:\Users\BVD\.gemini\config\plugins\magnitude-subagent\ui-src"
npm test
npm run typecheck
npm run doctor
npm run build
Pop-Location
```
Expected: `npm run doctor` shows `fail: 0` AND `[ok] built-astryx-purity` (zero inline style findings); `typecheck`, `test`, and `build` all pass.

- [ ] **Step 6: Commit Pass 3**

```powershell
git add ui-src/src/components/ChatHeader.tsx ui-src/src/components/LiveRunBanner.tsx ui-src/src/MagnitudeChatPage.tsx server/src/magnitude_subagent/ui/chat.html
git commit -m "refactor(ui): adopt Astryx Layout shell, responsive header, collapsible live banner"
```

---

### Task 4 (Pass 4): ChatMessageList Direct Children, Composer Integration, and Rubric Polish

**Files:**
- Modify: `ui-src/src/MagnitudeChatPage.tsx`
- Modify: `ui-src/src/chatState.test.ts` (if helper formatting changes)
- Rebuild: `server/src/magnitude_subagent/ui/chat.html`

**Interfaces:**
- Consumes: `ChatMessageList`, `ChatMessage`, `ChatMessageBubble`, `ChatMessageMetadata`, `ChatComposer` from `@astryxdesign/core/Chat`; Astryx block examples (`ChatMessageMetadataFooter`, `ChatComposerFooterActions`).

- [ ] **Step 1: Inspect Astryx Chat block examples for idiomatic patterns**

Run inside `ui-src/`:
```powershell
npx astryx template ChatMessageMetadataFooter
npx astryx template ChatComposerFooterActions
```

- [ ] **Step 2: Fix `ChatMessageList` children structure and empty/loading/error states**

In `ui-src/src/MagnitudeChatPage.tsx`:
- Render `ChatMessage` elements directly inside `ChatMessageList` using React `<Fragment key={...}>` instead of wrapping each user+assistant pair in `<VStack>` (preserves `ChatMessageList`'s native `gap`, `align`, and `role="log"` spacing).
- Ensure `emptyState` displays only when `transcript.length === 0 && !(sending && pendingPrompt)`.
- Use `ChatComposer`'s `status` prop when `errorText` is composer-related or keep `Banner` cleanly dismissible without trapping focus.
- Verify light/dark theme switching (`applyDocumentTheme` + `<Theme mode={colorMode}>`) has no hardcoded colors.

- [ ] **Step 3: Run Pass 4 verification gate + Astryx Rubric Review**

Run:
```powershell
Push-Location "C:\Users\BVD\.gemini\config\plugins\magnitude-subagent\ui-src"
npm test
npm run typecheck
npm run doctor
npm run build
Pop-Location
```
Then perform a read-only Astryx `is-my-code-good` rubric pass across all 7 categories (`App fit and task completion`, `Astryx components`, `Icons`, `Styling`, `Layout`, `Images and assets`, `Code health`), citing exact file:line evidence for each.

- [ ] **Step 4: Commit Pass 4**

```powershell
git add ui-src/src/MagnitudeChatPage.tsx server/src/magnitude_subagent/ui/chat.html
git commit -m "fix(ui): flatten ChatMessageList children and polish empty/loading/error states"
```

---

### Task 5 (Pass 5): End-to-End Repository Verification & Loopy Run Receipt

**Files:**
- Verify: `ui-src/` and `server/` (no new code changes unless a regression is caught)

- [ ] **Step 1: Run full repository verification suite (`AGENTS.md` §2)**

Run from `C:\Users\BVD\.gemini\config\plugins\magnitude-subagent`:
```powershell
Push-Location "C:\Users\BVD\.gemini\config\plugins\magnitude-subagent"
npm --prefix ui-src test
npm --prefix ui-src run typecheck
npm --prefix ui-src run doctor
npm --prefix ui-src run build
uv --directory server run pytest -v -W error
uv --directory server run --no-sync magnitude-subagent doctor --offline --json
git status --short
Pop-Location
```
Expected:
- `ui-src` tests, `typecheck`, `doctor` (0 fails, 0 purity/alignment warnings), and `build` all pass.
- `pytest -v -W error` passes with 0 warnings/failures.
- `magnitude-subagent doctor --offline --json` reports healthy status.
- `git status --short` shows no untracked `node_modules/` or temporary artifacts.

- [ ] **Step 2: Produce Final Loopy Run Receipt**

Emit the standard `loopy/references/run.md` receipt summarizing:
- Exact baseline commit & final commit hash
- Scope (`ui-src/**`, `server/src/magnitude_subagent/ui/chat.html`)
- Acceptance check commands & pass/fail results
- Pass-by-pass actions (`kept` / `reverted`)
- Terminal state (`Success` / `Exhausted` / `No progress` / `Blocked`) and remaining follow-ups (if any).
