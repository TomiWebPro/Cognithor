# [P1] Broken-symlink jail escape in `path_guard` defeats FS write confinement

- Status: done
- Area: security
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `apps/_lib/path_guard.py:99-108, 121-133` (`resolve_fs_path` with `allow_missing_leaf`)
  - `apps/write_to_file/handler.py:12-25` (`open(abs_path, "w")`)
  - `apps/patch_apply/handler.py:228-235, 283-287` (`allow_missing_leaf=is_new` write path)

## Problem
For write targets, `resolve_fs_path(..., allow_missing_leaf=True)` validates only the nearest **existing** ancestor and skips the final-component `realpath` check when `os.path.exists(abs_path)` is false. But `os.path.exists()` returns `False` for a **broken symlink**:

```python
# apps/_lib/path_guard.py:99-108
if allow_missing_leaf and not os.path.exists(abs_path):
    probe = abs_path
    while True:
        parent = os.path.dirname(probe)
        if parent == probe or os.path.exists(probe):
            break
        probe = parent        # validates NEAREST EXISTING ANCESTOR only
...
# :121-133
if os.path.exists(abs_path):          # False for a broken symlink
    real_target = os.path.realpath(abs_path)
    ...
else:
    resolved = abs_path               # returns the un-resolved symlink path
```

`write_to_file` then does `open(abs_path, "w")` (`:25`), which **follows the symlink** and creates/overwrites its out-of-jail target. A symlink inside the allowed root whose target does not yet exist (e.g. `workspace/link -> ~/.ssh/authorized_keys`, `-> /etc/cron.d/evil`, or `-> ~/.bashrc`) bypasses containment entirely; the guard sees a valid in-jail parent and the target check is skipped. Verified against current code: a `workspace/escape_link -> <outside>/outside.txt` (target absent) made `resolve_fs_path` return the link path and the write created the file outside the root. This is a deterministic, non-raced exploit (not the general realpath↔open TOCTOU). Not covered by #013/#079 (different jail gaps), #066 (size guards), or #130 (helper duplication).

## Why it matters (vision link)
VISION.md:27 "Safe by default: `terminal` jailed …" and the FS-jail promise behind #013/#079. Arbitrary file write outside the workspace escalates to code execution (cron/shell profiles/ssh keys).

## Suggested fix
In `resolve_fs_path`, when `allow_missing_leaf=True`, resolve the final component with `os.path.realpath(abs_path)` (follows even broken symlinks) and run the containment check on that resolved path before returning. Alternatively open with `O_NOFOLLOW|O_EXCL` and re-check `realpath` immediately before writing. Apply to both `write_to_file` and `patch_apply` new-file paths. Observe via the simulator: writing through an in-jail symlink to an out-of-jail target must be denied, while ordinary new-file creation inside the root still works.

## Builder notes
Fixed in commit `fix: 136-path-guard-broken-symlink-jail-escape` (single-point fix in the shared `apps/_lib/path_guard.py` — no dept-owned app dirs or new helpers touched). `resolve_fs_path` now resolves the FULL path with `os.path.realpath` (including the final component) and runs the allowed-roots containment check on that resolved path, then returns it. realpath follows a symlink at the leaf even when its target is absent, so an in-root broken symlink pointing at an out-of-root target is denied before any caller can `open(path, "w")` through it. This covers every caller of the shared guard (write_to_file, patch_apply, and the read-only apps) at one point; the old `allow_missing_leaf` nearest-existing-ancestor walk-up / existence-based special case is removed, with the parameter retained for API compatibility. `must_exist`/`expect` checks now run against the resolved path.

Observed via the simulator (open → execute → READ context) in `tests/sim_observe.py` semantics: with write_to_file confined by `fs_allow_roots` to a temp workspace containing `escape_link -> <outside>/pwned.txt` (target absent), the execute now returns `success: false` with `Path access denied ... resolves outside allowed roots`, the tab/past-actions show that denial, and `<outside>/pwned.txt` is NOT created. Before the fix the same execute returned `success: true` and created the out-of-jail file with `PWNED`. Control: an ordinary new-file write inside the root still returns `success: true` and creates the file. Full `python3 tests/sim_observe.py`: exit 0, 1713 lines, 0 harness failures, `OBSERVE SESSION COMPLETE`.
