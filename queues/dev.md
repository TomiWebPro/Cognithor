# Queue: dev (developer tools)
Owned app_ids: git, python_sandbox, terminal.
- [x] terminal (hardened: allowlist, no shell)
- [x] git — status/diff/log/commit scoped to working_dir config (path-guard scoped, shell=False, confirm gate for commit, output capped)
- [x] python_sandbox — restricted exec (isolated child, restricted builtins/imports, CPU+mem limits), timeout + stdout cap; confirm gate + per-agent timeout/output caps
