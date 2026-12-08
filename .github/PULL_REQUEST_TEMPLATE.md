## Summary

- What does this PR change and why?

## Verification

- [ ] `uv --directory server run pytest -v -W error` passes locally
- [ ] `uv --directory server run --no-sync magnitude-subagent doctor --offline --json` passes locally
- [ ] No personal paths, secrets, tokens, or OS-specific hook binaries introduced
- [ ] If `ui-src/` changed, `server/src/magnitude_subagent/ui/chat.html` was rebuilt
