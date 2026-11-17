# Queue: dev (developer tools)
Owned app_ids: git, text_diff, python_sandbox, terminal.
- [x] terminal (hardened: allowlist, no shell)
- [ ] git — status/diff/log/commit scoped to working_dir config
- [ ] text_diff — unified diff of two texts / working-dir files (difflib + path_guard); edit-verify step for coding loops (proposal: proposals/text_diff/SPEC.md); rank after git, before python_sandbox
- [ ] python_sandbox — restricted exec, timeout + stdout cap; reuse timeout/confirmation gates
