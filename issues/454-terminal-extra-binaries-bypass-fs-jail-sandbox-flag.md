# [P1] `terminal` filesystem jail is bypassed by `extra_binaries` file readers while results still report `sandbox=true`

- Status: done
- Area: security
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `apps/terminal/handler.py:35-36` — `_FS_ARG_BINARIES = {"cat", "ls"}`: the jail knows only two binary names
  - `apps/terminal/handler.py:295-309` — `_confined_argv()` early-returns unconfined argv for any binary not in that set (`binary_name not in _FS_ARG_BINARIES: return argv, None`)
  - `apps/terminal/handler.py:389-409` — `mode=extended` merges documented `extra_binaries` into the allowlist and runs `subprocess.run(argv, shell=False, cwd=workspace)` with no path confinement for those binaries
  - `apps/terminal/handler.py:429-432` — result echoes `"sandbox": policy["sandbox_filesystem"]` regardless of whether that binary's operands were confined
  - `apps/terminal/manifest.py:91,104-110,120` — `mode=extended`, `extra_binaries`, `sandbox_filesystem` are advertised operator knobs; `apps/terminal/handler.py:38-54` nudges the model toward `head`/`tail`/`grep`/`sed`/`find` via `_PREFERRED_APPS`
  - `README.md:94` — terminal 2.0.0 advertises "`mode=extended` adds configured extra binaries while keeping the jail"
  - Distinct from #424 (narrow `date`-via-absolute-path hole in the *default* allowlist), #425 (`mode=unrestricted`, `allowed_binaries is None`, shell on), #431 (env inheritance in shell modes), and done #069/#070/#179/#238 (which added the `cat`/`ls` confinement and explicitly left it at two names).

## Problem

The per-agent tunable-allowlist rewrite makes "keeping the jail" false for every
path-taking binary except `cat` and `ls`. `_confined_argv()` deliberately skips
confinement for anything else:

```python
# apps/terminal/handler.py:307-309
binary_name = os.path.basename(argv[0])
if binary_name not in _FS_ARG_BINARIES:
    return argv, None
```

Verified by calling the real `TerminalHandler.execute()` on this checkout (read-only
commands, no files modified):

```
cat /etc/hostname                        cfg={"mode":"safe"}
  -> success=False, sandbox=True,
     error="Filesystem confinement: Path access denied: '/etc/hostname' resolves outside allowed roots [/home/tomi/Cognithor, /tmp]"

head -n 1 /etc/hostname                  cfg={"mode":"extended","extra_binaries":"head"}
  -> success=True, sandbox=True, stdout='Automation\n'

sed -n 1p /etc/hostname                  cfg={"mode":"extended","extra_binaries":"sed"}
  -> success=True, sandbox=True, stdout='Automation\n'
```

`find`, `tail`, `grep` and any other file-reading binary added through the documented
`extra_binaries` knob behave the same way: path operands are passed to `subprocess.run`
unconfined, while the result and tab interface still tell the agent (and the operator)
`sandbox=True`. The agent can read arbitrary files readable by the service UID
(`/etc/passwd`, same-UID home files, raw service DB bytes) and replay them off-host
through `fetch_url`/`http_api`. Because `_PREFERRED_APPS` actively recommends `head`,
`tail`, `grep`, `sed` and `find` for common jobs, this is a natural workflow, not an
exotic configuration. `PUT /agents/{id}/apps/terminal/config` can set that knob with
any JWT (open #214), so this is also a privilege boundary, not just a default.

## Why it matters (vision link)

VISION.md:26-27 requires "Safe by default: `terminal` jailed ... no secrets in code",
and VISION.md:31 names "unjailed shell" and "secrets" as the auditor's security lens.
A safety flag that claims confinement while the process reads outside the jail is
worse than no claim: neither the operator nor the model can tell that the boundary is
gone, so the tab-world gives a false picture of what the agent can do (VISION.md:22-23).

## Suggested fix

Stay inside `apps/terminal` (no core edits): generalise the confinement rather than
widening the two-name set. In safe/extended mode with `sandbox_filesystem=true`, run
every non-flag argv token of every allowed binary through `resolve_fs_path` (or deny
path-taking binaries unless their operands were explicitly confined), with an explicit
small table for binaries whose arguments are not paths. Add `head`, `tail`, `sed`,
`find`, `grep`, `awk`, `dd`, `curl`, etc. to the covered set before any of them can be
admitted via `extra_binaries`. Set the result's `sandbox` field from the confinement
actually applied on that call, not from the static policy flag. Fix in one session:
handler + manifest wording + one simulator observation of a denied `head /etc/hostname`
and an allowed jailed `head <workspace file>`.

## Builder notes
Batch-B (8af15d5/7296401, merged 003aa26): fix + regression test; 91 targeted green, sim_observe green. Encrypted-DB live paths structurally covered (no SQLCipher driver on box).

