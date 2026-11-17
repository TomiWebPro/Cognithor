# Queue: dev (developer tools)
Owned app_ids: git, python_sandbox, terminal.
- [x] terminal (hardened: allowlist, no shell)
- [x] git — status/diff/log/commit scoped to working_dir config (path-guard scoped, shell=False, confirm gate for commit, output capped)
- [ ] python_sandbox — restricted exec, timeout + stdout cap; reuse timeout/confirmation gates
