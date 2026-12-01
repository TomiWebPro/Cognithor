# [P1] terminal reports sandbox=true in unrestricted mode while the FS jail is never applied

- Status: done
- Area: security
- Found: 2026-11-27 by cognithor-audit (run #audit-2026-11-27-issue-finder)
- App/core paths:
  - `apps/terminal/handler.py:143-152` — `mode=unrestricted` sets `allowed_binaries=None`; `sandbox_filesystem` is still read from config at `:152`
  - `apps/terminal/handler.py:304-305` — `_confined_argv` returns argv unchanged whenever `allowed_binaries is None`
  - `apps/terminal/handler.py:253-262` — `date` file-operand guard is nested under `if allowed is not None`, so it is also skipped
  - `apps/terminal/handler.py:389-399` — with `allow_shell=False` the no-shell validation path is taken, making the jail the only remaining file containment
  - `apps/terminal/handler.py:432` — result field `"sandbox": policy["sandbox_filesystem"]`
  - `apps/terminal/handler.py:476-479` — tab interface omits the `no fs jail` flag when `sandbox` is truthy
  - `apps/terminal/manifest.py:120-123` — `sandbox_filesystem` says "Forced off when allow_shell=true"; it does not say it is ignored in unrestricted mode

## Problem
`build_policy` keeps `sandbox_filesystem` from config even in
`mode=unrestricted`, but every enforcement site is gated on
`allowed_binaries is not None`, which is `None` in that mode:

```python
# apps/terminal/handler.py:143-152
if mode == "unrestricted":
    allowed = None
sandbox = _as_bool(cfg.get("sandbox_filesystem"), mode != "unrestricted")  # cfg=True -> True

# apps/terminal/handler.py:304-305
if policy["allowed_binaries"] is None or not policy["sandbox_filesystem"]:
    return argv, None        # no resolve_fs_path for cat/ls operands
```

With `allow_shell` explicitly false, shlex tokenization and the metacharacter
filter still run, so the path jail is the only thing confining file reads — and
it is silently disabled. Observed with the working-tree handler:

```
execute_command("cat /etc/passwd", app_config={
    "mode":"unrestricted", "allow_shell":False, "sandbox_filesystem":True})
  -> success=True, sandbox=True, shell=False, policy_notes=[],
     stdout="root:x:0:0:root:/root:/bin/bash\n..."
```

The operator set `sandbox_filesystem=true`, and both the execute result and
the tab interface report the jail as active, yet no confinement is applied.
This is a different branch from #424 (`allowed is None` here vs. a basename
mismatch there) and no existing issue covers `sandbox_filesystem` being
ignored in unrestricted mode.

## Why it matters (vision link)
`VISION.md:26-27`: "Safe by default: `terminal` jailed ...". `VISION.md:22-23`:
"Every app human-drivable through the simulator ... a human must always be able
to step into the agent's shoes." A falsified `sandbox: True` state makes the
jail unobservable in the simulator, so a human cannot see that confinement is
absent — the opposite of the harness's core contract.

## Suggested fix
App-shaped, in `apps/terminal/handler.py` + `apps/terminal/manifest.py` only —
no core change:
1. Make enforcement depend on `policy["sandbox_filesystem"]` alone, not on
   `allowed_binaries is None`: in `_confined_argv` (`:304-305`) confine `cat`/`ls`
   operands whenever `sandbox_filesystem` is true, and apply the `date`
   file-operand guard outside the `allowed is not None` block (`:253`).
   OR force `sandbox=False` whenever `mode=unrestricted` and report that
   truthfully in the result and interface if the intent is "no jail ever".
2. Align `manifest.py:120-123` with the chosen behavior so it states that
   `sandbox_filesystem` is forced off in unrestricted mode (not only when
   `allow_shell=true`).
3. Add one observed smoke via `tests/sim_observe.py` for
   `{"mode":"unrestricted","allow_shell":False,"sandbox_filesystem":True}`:
   either `cat` outside an allowed root is refused with `sandbox: True`, or
   the result and tab clearly report `sandbox: False` with a policy note.

## Builder notes
Batch-B (8af15d5/7296401, merged 003aa26): fix + regression test; 91 targeted green, sim_observe green. Encrypted-DB live paths structurally covered (no SQLCipher driver on box).
