# [P0] git app follows a `.git` file `gitdir:` pointer outside the jail (read + commit write)

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `apps/git/handler.py:110-113` (`_is_in_git_dir` checks only path components)
  - `apps/git/handler.py:115-131` (`_resolve_repo_dir` validates only the working dir, then returns it)
  - `apps/git/handler.py:158-192` (`_check_exec_config` runs `git -C repo config --list -z`, which follows the pointer)
  - `apps/git/handler.py:242-265` (`log` reads objects from the redirected gitdir; confirmed `commit` at `:261-265` writes objects/refs there)
  - `apps/write_to_file/handler.py:49-73` + `apps/_lib/path_guard.py:74-136` (a model can write a regular `.git` file inside the jail; containment is checked for the path, not for where git follows it)

## Problem

`_is_in_git_dir()` only asks whether `".git"` is a *component of the working_dir path*. It does not check whether `<repo>/.git` is a regular file containing a `gitdir:` pointer. Git natively supports that form for worktrees/submodules, so every git subcommand silently redirects its metadata directory to an attacker-chosen path — including the pre-flight config probe.

Reproduced on this box with the exact argv and minimal env from the handler. The `.git` file is created inside the allowed root via the normal `write_to_file` path; the pointed-to gitdir is outside it:

```
git init -q $OUTSIDE; git init -q $REPO
# commit once in each so both gitdirs have objects
cd $REPO && mv .git .gitdir-real
printf 'gitdir: %s/outside/.git\n' "$TMP" > .git
git -C $REPO log --oneline -n 1      # => prints the OUTSIDE repo's commit
git -C $REPO commit -am pwn          # => outside HEAD moves to the new commit;
                                     #    $REPO/.gitdir-real HEAD is unchanged
```

Observed: `outside HEAD before: 4e93e19…` → `after: 7aad2f7…`, with the new commit authored through the in-jail `working_dir`. `_check_exec_config` reports a clean repo because it too reads the *external* config; no execution-capable key is needed for the escape.

This is worse than a read oracle: open issue #182 already notes the service DB (JWT signing secret) lives in the default jail root, and this pointer extends git's effective reach to any path the service UID can read or write, while the agent sees only a normal `git log`/`git commit` result.

## Why it matters (vision link)

`VISION.md:26-27` requires "Safe by default: terminal jailed, network calls capped … no secrets in code" and `VISION.md:31` names "unjailed shell"/"secrets" as first-class security areas. A single in-jail config file turns an `apps/git` commit into a write outside the filesystem jail, so the jail's security boundary no longer holds. `VISION.md:22-23` also requires a human to rehearse safely in the simulator; this side effect is invisible in the rendered tab.

## Suggested fix

App-shaped, dev dept owns `apps/git/` — no core or `_lib` edits.

1. In `_resolve_repo_dir`, after `resolve_fs_path`, reject a repo whose `<repo>/.git` is a regular file (or parse `gitdir: <path>` from it, resolve the target with `resolve_fs_path(app_config=...)`, and require it to stay inside an allowed root). Return the existing `PathAccessError`/`_fail` shape with an observable policy error.
2. Defense in depth: pin `--git-dir=<resolved in-jail gitdir>` and `--work-tree=<repo>` explicitly in both `_check_exec_config` and `_run_git` so a pointer can never redirect git again.
3. Keep result shapes, output caps, timeout clamp, minimal `_GIT_ENV`, the confirm gate and the #175/#228 config guards unchanged.
4. Observe via `python -m cli_service.server -s`: a normal repo's `status`/`diff`/`log`/`commit` still work; after planting a `.git` file pointing outside the roots, the operation returns an observable policy error and no external object/ref changes.

## Builder notes

Fix-dept run on `build/test` (newest-first tail attack; second issue of the
run). Synced with `origin/main` — "Already up to date", no conflict. Took the
highest-numbered open issue remaining after #238. App-shaped, confined to
`apps/git/handler.py` — no core, `_lib`, `api_service`, `endpoint`, README,
BATCH-QUEUE or `queues` edits.

What changed:
- Added `_resolve_git_dir(repo, app_config)` (step 1). It resolves `<repo>/.git`
  through the shared `resolve_fs_path` (realpath + containment, so a symlinked
  `.git` out of the jail is refused too). A normal `.git` directory is used as
  the gitdir. A regular `.git` file is parsed for `gitdir: <path>`; relative
  targets are anchored at the repo root and the target is resolved through
  `resolve_fs_path(must_exist=True, expect="dir")`, so an out-of-root pointer
  raises the observable `PathAccessError` shape. Repos with no `.git` entry or
  an unusable entry are refused rather than letting git guess a parent repo.
- Added `_git_base_cmd(repo, gitdir)` pinning `--git-dir=<resolved gitdir>` and
  `--work-tree=<repo>` (step 2). Both `_check_exec_config` (so the pre-flight
  config probe reads the in-jail config) and `_run_git` (status/diff/log/commit
  and `git add`) now use it — a pointer or `core.worktree` can no longer
  redirect git. Result shapes, output caps, timeout clamp, minimal `_GIT_ENV`
  and the #175/#228 config guards / confirm gate are unchanged (step 3).

Observation (step 4), via direct `execute_git` with `fs_allow_roots` set to an
in-jail root and the pointed-at gitdir outside it:
- Normal repo: `status` and `log` → success, exit 0; sim_observe git
  `status`/`log`/`commit` all still succeed.
- Planted `.git` file with `gitdir: <outside>/.git`: `log` and a confirmed
  `commit` → success=False with an observable path-access policy error; the
  outside repo HEAD is unchanged (no external object/ref write).
- Symlinked `.git` to the outside gitdir → refused with the same policy error.
- Legitimate in-jail `.git` pointer (worktree form) → `log` still succeeds.

Required verification:
- `python3 tests/sim_observe.py` → EXIT=0 (baseline EXIT=0); git status/log/
  commit lines unchanged and `OBSERVE SESSION COMPLETE` present.
- `python3 -m pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q`
  → 22 passed (baseline 22 passed) — no new failures.
- Extra: `python3 -m pytest tests/test_apps_git.py -q` → 3 passed.

Code fix + this status flip are one commit: `fix: 237 git gitdir pointer jail escape`.

