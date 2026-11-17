# Queue: dev (developer tools)
Owned app_ids: git, text_diff, python_sandbox, terminal.
- [x] terminal (hardened: allowlist, no shell)
- [x] git — status/diff/log/commit scoped to working_dir config (path-guard scoped, shell=False, confirm gate for commit, output capped)
- [ ] text_diff — unified diff of two texts / working-dir files (difflib + path_guard); edit-verify step for coding loops (proposal: proposals/text_diff/SPEC.md); rank after git, before python_sandbox
- [x] python_sandbox — restricted exec (isolated child, restricted builtins/imports, CPU+mem limits), timeout + stdout cap; confirm gate + per-agent timeout/output caps
