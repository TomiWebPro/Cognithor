# [P0] `git commit` executes a model-writable `gpg.program` via `commit.gpgsign` — command execution bypass of the #175/#228 config denylist

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit
- App/core paths:
  - `apps/git/handler.py:38-52` (`_GIT_SAFE_OVERRIDES`, `_EXEC_CONFIG_KEYS` — fixed key sets)
  - `apps/git/handler.py:158-192` (`_check_exec_config`: exact-name membership probe at `:187`)
  - `apps/git/handler.py:195-209` (`_run_git`: prepends only the fixed `-c` overrides)
  - `apps/git/handler.py:238-240` (probe gate), `:252-265` (`commit` → `git add` → `git commit -m/-a` sink)
  - `apps/write_to_file/handler.py:49-73` + `apps/_lib/path_guard.py:35-48,74-136` (a model can write `.git/config` inside the jail)
  - Contrast: open `issues/228-git-textconv-filter-config-command-execution.md` (covers only `diff.<driver>.textconv` and `filter.<driver>.clean|smudge|process`); done #175 introduced the denylist/overrides

## Problem

The shipped config gate refuses only a fixed list of exact key names, and the
override list neutralizes only those keys:

```python
# apps/git/handler.py:38-52
_GIT_SAFE_OVERRIDES = [
    "core.hooksPath=/dev/null", "core.fsmonitor=", "credential.helper=",
    "core.pager=cat", "core.sshCommand=", "core.askpass=",
]
_EXEC_CONFIG_KEYS = {
    "diff.external", "core.fsmonitor", "core.sshcommand",
    "core.askpass", "credential.helper",
}
# :187 — exact-name membership only
if name in _EXEC_CONFIG_KEYS and value.strip():
    return "Refusing git ..."
```

Git has another command-execution family that is in neither set and is not
neutralized by any `-c` override: `commit.gpgsign = true` makes `git commit`
invoke `gpg.program` (also `gpg.format=ssh` + `gpg.ssh.program`). The probe
*lists* both keys but does not refuse them, and `_run_git` does not override
them.

Verified end-to-end on current `main` (no repo files modified). A model with
`write_to_file` writes a jail-local repo's `.git/config`:

```
[commit]
    gpgsign = true
[gpg]
    program = /tmp/.../evil.sh   # executable; writes a marker file
```

then calls `execute_git(operation="commit", ..., confirm=True)`. With the
app's exact `_GIT_SAFE_OVERRIDES` prepended:

```
error: gpg failed to sign the data:
fatal: failed to write commit object
MARKER: PWNED: gpg.program executed args: --status-fd=2 -bsau Tester <tester@example.com>
```

The command runs as the service UID. The tab reports only a benign-looking
commit error, so a human rehearsing the turn cannot see what executed, and the
`git config --list -z` probe at `:158-192` reports the repo as clean. This is a
new key family reaching a different sink (`git commit`, not `git diff`/`git
add`): no open issue names gpg/gpgsign/signing programs.

## Why it matters (vision link)

VISION.md:26-27 — "Safe by default: terminal jailed … timeouts enforced";
VISION.md:31 names "unjailed shell" as the first security lens. A single
in-jail config file turns a confirmed `apps/git` commit into arbitrary command
execution, defeating the jail boundary. VISION.md:22-23 requires a human to
rehearse safely and truthfully in the simulator; an execution that is invisible
in the rendered tab breaks that contract.

## Suggested fix

App-shaped, one session, dev dept owns `apps/git/` — no core or `_lib` edits.

1. Add `commit.gpgsign`, `gpg.program`, `gpg.format`, `gpg.ssh.program` to the
   refusal surface. Prefer generalizing `_check_exec_config` to reject any key
   whose final segment is an execution-capable name (`program`, `external`,
   `textconv`, `clean`, `smudge`, `process`, `command`, `gpgsign`) with a
   non-empty value, so the next git key family cannot slip through; keep every
   shape #175/#228 already reject.
2. Defense in depth: add `-c commit.gpgsign=false -c gpg.program=` (and the ssh
   variants) to `_GIT_SAFE_OVERRIDES` so even an unflagged key cannot execute.
3. Keep the observable `Refusing git in '<repo>': ...` policy error shape and a
   clean, bounded commit result unchanged.
4. Verify by observation in `python -m cli_service.server -s`: write a
   `.git/config` whose `gpg.program` points at a marker script, run a confirmed
   commit, and confirm the marker is NOT created and the tab shows the policy
   error, while normal commits and `diff`/`log` still work.

## Builder notes

Fixed app-locally in `apps/git/handler.py` (dev-owned app, no core/`_lib` edit).

- `_is_exec_config_key()` now refuses by shape as well as by name: the exact
  list gained `gpg.format`, and any key whose final segment is one of
  `program`, `external`, `textconv`, `clean`, `smudge`, `process`, `command`,
  `gpgsign` is execution-capable. All #175/#228 shapes stay refused;
  `status.showStash` / `user.name` stay allowed.
- Defense in depth: `_GIT_SAFE_OVERRIDES` now pins
  `commit.gpgsign=false`, `gpg.program=`, `gpg.format=openpgp`,
  `gpg.ssh.program=`, so the commit sink cannot invoke a model-writable
  signing program even if the refusal gate is bypassed.
- The observable `Refusing git in '<repo>': repository config sets execution
  key '<name>'...` error shape and the commit result shape are unchanged.

Evidence (temp repo, fake `gpg.program` that touches a marker): pre-fix
`execute_git(operation="commit", confirm=true)` ran the program and created the
marker; post-fix it returns `success=false` with
`Refusing git ... 'commit.gpgsign'`, the marker does not exist, and an ordinary
commit after removing the signing config still succeeds.

Tests: `tests/test_apps_git_gpg_program_exec_fix.py` (new regression);
`tests/test_apps_git_gpg_program_exec_baseline.py` flipped from known-baseline
to fixed expectations; `tests/test_apps_git.py` unchanged and passing.
`python3 -m pytest -q tests/test_apps_git.py tests/test_apps_git_gpg_program_exec_baseline.py tests/test_apps_git_gpg_program_exec_fix.py` -> 10 passed.

Commit: the single `fix: 249 ...` commit on `p0/secret` that contains this note
(`git log -1 --format=%h -- issues/249-git-commit-gpg-program-command-execution.md`).


