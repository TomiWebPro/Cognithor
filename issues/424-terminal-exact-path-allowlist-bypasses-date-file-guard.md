# [P1] terminal exact-path allowlist bypasses the date file-operand FS-jail guard

- Status: done
- Area: security
- Found: 2026-11-27 by cognithor-audit (run #audit-2026-11-27-issue-finder)
- App/core paths:
  - `apps/terminal/handler.py:237-262` — allowlist checks and `date` file-operand guard
  - `apps/terminal/handler.py:240-245` — new exact-path allowlist branch (the regression)
  - `apps/terminal/handler.py:254` — guard keys on raw `first == "date"`
  - `apps/terminal/handler.py:297-309` — `_confined_argv` uses `os.path.basename(argv[0])` and confines only `cat`/`ls`
  - `apps/terminal/handler.py:406-434` — `subprocess.run` + result `"sandbox"` field at `:432`
  - `apps/terminal/manifest.py:97-100` — config schema documents absolute paths in `allowed_binaries`
  - Related (done, did not cover path-qualified binaries): `issues/179-terminal-date-file-operand-jail-escape-p1.md`, `issues/238-terminal-date-reference-file-jail-escape.md`

## Problem
The in-flight terminal rewrite lets `allowed_binaries` accept an absolute path
(`apps/terminal/manifest.py:99`: "Comma/space-separated names (or absolute
paths)"). But the `date -f/-r` jail guard added for #179/#238 tests the raw
first token:

```python
# apps/terminal/handler.py:240-245,253-257
if "/" in first or first.startswith("."):
    if first not in allowed:          # /usr/bin/date IS allowlisted here
        return None, (...)
...
if (
    first == "date"                   # False for "/usr/bin/date" -> guard skipped
    and policy["sandbox_filesystem"]
    and _date_reads_file_operand(argv)
):
    return None, (...)
```

`_confined_argv` then resolves the basename and confines only `cat`/`ls`
(`:307-309`), so `date`'s operands never reach `resolve_fs_path`. Observed on
this box with the working-tree handler:

```
execute_command("/usr/bin/date -f /etc/hostname",
                app_config={"mode":"safe","allowed_binaries":"/usr/bin/date"})
  -> success=True, sandbox=True, mode="safe", error=None
     stderr="date: invalid date 'Automation'\n"   # contents of /etc/hostname
execute_command("date -f /etc/hostname", app_config={"mode":"safe"})
  -> success=False  # bare-name guard still fires
```

An agent can read an arbitrary host file while the result and the tab
interface still report the filesystem sandbox as active. The old code rejected
all path-prefixed binaries, so this form was unreachable before the rewrite;
the guard was silently lost when exact-path allowlisting was added.

## Why it matters (vision link)
`VISION.md:26-27`: "Safe by default: `terminal` jailed, ... no secrets in
code." and `VISION.md:31`: "Security: unjailed shell, unbounded fetch ...". The
result lies about containment (`sandbox: True`), so a human driving the
simulator (`VISION.md:22-23`) cannot observe that the jail was bypassed. This
reopens the exact #238 escape through the new config surface.

## Suggested fix
App-shaped, in `apps/terminal/handler.py` only — no frozen core change:
1. Apply the `date` guard to path-qualified binaries by comparing
   `os.path.basename(first) == "date"` (or by normalizing allowlisted paths to
   their basename before validation) at `:254`.
2. Alternatively/additionally add `date` to `_FS_ARG_BINARIES` (`:36`) so its
   operands go through `resolve_fs_path` like `cat`/`ls`, and keep the
   `-f/-r` refusal.
3. Add one observed smoke via `tests/sim_observe.py` for
   `{"mode":"safe","allowed_binaries":"/usr/bin/date"}` with
   `date -f <outside-jail path>`; confirm the command is refused and the tab
   reports the jail as active.

## Builder notes
Batch-B (8af15d5/7296401, merged 003aa26): fix + regression test; 91 targeted green, sim_observe green. Encrypted-DB live paths structurally covered (no SQLCipher driver on box).
