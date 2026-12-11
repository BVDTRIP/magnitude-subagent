# Reliability Core publication plan

**Goal:** Integrate the verified Reliability Core snapshot without overwriting existing work or representing partial live results as a solved orchestration problem.

**Baseline:** latest remote main (includes the MCPRush badge). Source snapshot: 3211a14. Preserve the source branch.

- [x] Compare local installation and remote main; integrate in a separate worktree.
- [x] Verify backend with warnings as errors (382 passed, 6 skipped in the CI-equivalent dependency setup), offline doctor, UI tests (72 passed), typecheck and reproducible bundle.
- [x] Check the publication tree and branch history for private paths and secret prefixes.
- [ ] Open a PR and merge only with all required checks green.`n- [ ] Fast-forward the clean installed checkout only after verifying the merged contents and run the installed offline doctor.

**Live evidence from the original campaign:** Qwen 3.5 4B gave the correct answer in 3/3 after the prompt change; the full recursive chain was evidenced in 1/3. The five-role sequence was not demonstrated end to end. The Microsandbox probe checks only a fixed guest fixture; it does not certify SDK shell isolation. BFCL 3/3 applies only to the selected simple Python fixtures.
