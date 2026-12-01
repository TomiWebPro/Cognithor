# [P1] `terminal` allowlist admits shells/interpreters while still reporting `sandbox=true`

- Status: done
- Area: security
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `apps/terminal/handler.py:140-152` — `build_policy()` merges operator-supplied `allowed_binaries`/`extra_binaries` into the allowlist with no binary-class check.
  - `apps/terminal/handler.py:237-252` — `_validate_and_tokenize_command()` checks only `argv[0]`'s *name* against that set; the rest of the argv is never classified.
  - `apps/terminal/handler.py:58` — `_FORBIDDEN_CHARS = re.compile(r"[;|&><`$(){}\\]|\n|\r")` — spaces, quotes and `-c` are legal tokens, so a shell/interpreter carries its own program inside a single allowed argv.
  - `apps/terminal/handler.py:304-309` — `_confined_argv()` early-returns for any binary not in `_FS_ARG_BINARIES = {"cat", "ls"}`, so a shell/interpreter's operands never see `resolve_fs_path()`.
  - `apps/terminal/handler.py:389-415` — `subprocess.run(run_target, shell=policy["allow_shell"], ...)` runs the admitted binary; `:359` and `:432` still echo the *static* `policy["sandbox_filesystem"]` flag into every result.
  - `apps/terminal/manifest.py:13` — "mode=extended keeps the jail but adds extra_binaries (e.g. git, pytest, python3, make)"; `:99` gives `git,pytest,python3` as the example `allowed_binaries` value.
  - Contrast: `issues/009` (done) removed `python3` from the **default** allowlist under `shell=True`; #454 covers *path operands of file readers*; #425 covers `mode=unrestricted`.

## Problem

The tunable-allowlist policy treats `allowed_binaries`/`extra_binaries` as opaque names. Any shell or general-purpose interpreter added through those documented knobs is admitted into `safe`/`extended` mode while `sandbox_filesystem` stays on and is reported as `True`:

```python
# apps/terminal/handler.py:147-149
allowed = frozenset(explicit) if explicit else DEFAULT_ALLOWED_BINARIES
if extra:
    allowed = frozenset(set(allowed) | set(extra))   # no binary-class check

# handler.py:304-309
if binary_name not in _FS_ARG_BINARIES:              # {"cat", "ls"}
    return argv, None                                # bash/python argv unconfined
```

Verified by calling the real `execute_command()` on this checkout (read-only commands, nothing modified):

```
cfg={"mode":"safe","extra_binaries":"bash","sandbox_filesystem":True}
bash -c 'cat /etc/hostname'
  -> success=True, mode=safe, shell=False, sandbox=True, stdout='Automation\n'

cfg={"mode":"extended","extra_binaries":"python3","sandbox_filesystem":True}
python3 -m json.tool /etc/hostname
  -> success=True, sandbox=True  (arbitrary module invoked, path outside jail read)

cfg={"mode":"safe","allowed_binaries":"bash","sandbox_filesystem":True}
bash -c 'id' -> success=True, sandbox=True, stdout='uid=1000(tomi) ... sudo ... docker'
```

`bash -c '...'` needs **no shell metacharacter at all** (spaces and quotes pass `_FORBIDDEN_CHARS`), so neither the metacharacter filter nor any path-confinement generalization stops it. The process runs with the service UID (including its `sudo`/`docker` group memberships), can read `/etc/passwd` and same-UID service DBs, and can replay them off-host via `fetch_url`/`http_api`. Every result — and therefore every tab rebuild — still advertises `sandbox: True` and `mode: safe/extended`, so neither the model nor a human stepping through `python -m cli_service.server -s` can tell the boundary is gone. Because `PUT /agents/{id}/apps/terminal/config` is reachable with any JWT (open #214), this is a privilege boundary, not merely a misconfiguration.

Non-duplication:
- #454 (open) is about *file-reading binaries* (`head`/`sed`/`find`/…) added via `extra_binaries` passing **path operands** unconfined; its fix is "generalize path confinement". `bash -c id` has no path operand, so that fix cannot close this hole.
- #009 (done) removed `python3` from the built-in default list under `shell=True`; it never examines operator-supplied allowlists on the current `shell=False` path, and the manifest still advertises `python3` as a jail-compatible extra binary.
- #425 is `mode=unrestricted` (`allowed_binaries is None`, shell on, jail intentionally off); #431 is env inheritance; #424/#552/#179/#238 are narrow `date`/operand escapes in the *default* allowlist. None names a shell/interpreter admitted via the config knobs.

## Why it matters (vision link)

`VISION.md:27` — "Safe by default: `terminal` jailed"; `VISION.md:31` — "unjailed shell … secrets" is the security lens. A flag that claims confinement while arbitrary code executes outside the jail is worse than no claim: it is a false picture of the agent's world (`VISION.md:22-23`), and `agent.md:38-42` makes the simulator the contract a human must be able to trust. The config surface is app-local, so the fix stays app-shaped.

## Suggested fix

Stay inside `apps/terminal` (no core edits, no `apps/_lib/` edits):

1. In `build_policy()`/`_validate_and_tokenize_command()`, refuse shells and general-purpose interpreters (`bash`, `sh`, `dash`, `zsh`, `python*`, `perl`, `ruby`, `node`, `php`, `awk`, `busybox`, …) in `allowed_binaries`/`extra_binaries` whenever `sandbox_filesystem=true`, with an observable error naming the rejected binary. Keep `mode=unrestricted` as the explicit opt-out.
2. Alternatively (or additionally) force `sandbox_filesystem=False` whenever such a binary is admitted, and set the result's `sandbox` field from the confinement actually applied on that call — never from the static policy flag.
3. Update `apps/terminal/manifest.py:13,99` to stop advertising `python3` as jail-compatible; document that shells/interpreters require `mode=unrestricted`.
4. Verify by observation, not assertion (`agent.md` rule 1): in `python -m cli_service.server -s`, configure `extra_binaries=bash` in safe mode, run `bash -c id`, and read the rebuilt tab — it must show a rejection with `sandbox=false`/no bogus claim; confirm jailed `echo`/`ls` still work and that #454's jailed `head <workspace file>` case still behaves as fixed.

## Builder notes
Batch-B (8af15d5/7296401, merged 003aa26): fix + regression test; 91 targeted green, sim_observe green. Encrypted-DB live paths structurally covered (no SQLCipher driver on box).

