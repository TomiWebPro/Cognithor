# [P0] `git` executes model-writable repo config (`diff.external` / `core.fsmonitor`) with the full host environment

- Status: done
- Area: security
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `apps/git/handler.py:110-121` (`_run_git`: `env = os.environ.copy()` then `subprocess.run(["git", ..., "-C", repo] + args, ...)`)
  - `apps/git/handler.py:75-85` (`_resolve_repo_dir` defaults to `"."`), `:146-151` (`status` -> `["status","--short","--branch"]`, `diff` -> `["diff"]`)
  - `apps/git/handler.py:1-8,manifest.py:4-8` ("read-only", "shell=False, argument lists only")
  - `apps/write_to_file/handler.py:59-74`, `apps/_lib/path_guard.py:35-48,74-119` (default roots include cwd; no `.git` exclusion)
  - `apps/python_sandbox/handler.py:23-27,303` (scrubbed `_SANDBOX_ENV`, contrast), `apps/terminal/handler.py:146-153` (strict allowlist, contrast)

## Problem

`_run_git` copies the **entire** parent process environment into the git child and lets git read repository config from a model-selectable `working_dir`:

```python
# apps/git/handler.py:110-121
def _run_git(repo, args, timeout_seconds):
    env = os.environ.copy()          # every host secret: provider API keys, JWT secret, DB key material, ...
    env.update(_GIT_ENV)             # only GIT_TERMINAL_PROMPT/LOCK/PAGER/locale
    return subprocess.run(["git", "--no-pager", "-C", repo] + args,
                          shell=False, cwd=repo, env=env, capture_output=True,
                          text=True, timeout=timeout_seconds)
```

`working_dir` defaults to `"."` — the agent workspace, which is inside the filesystem jail — and `write_to_file`/`edit_file` can write any path inside that jail; `path_guard.py` has no `.git` exclusion. So a model can write `.git/config` with `diff.external = <arbitrary command>` or `core.fsmonitor = <path>`, then call the *read-only* `diff` or `status` operation to make git execute it. Verified on this box in a throwaway repo: with `diff.external=/bin/echo`, `git diff` invoked it with git-supplied arguments; with `core.fsmonitor=/bin/echo`, `git status` invoked it too. `shell=False` and "argument lists only" are true for the direct argv but false in effect — the git subcommand becomes the shell. `confirm=true` gates only `commit`, not `status`/`diff`/`log`, and the model supplies `confirm` itself. The whole secret-bearing environment rides along, which is exactly the escape `python_sandbox`'s `_SANDBOX_ENV` was added to prevent (#099); `git` is neither allowlisted like `terminal` nor sandboxed like `python_sandbox`.

## Why it matters (vision link)

VISION.md:26-27 "Safe by default: `terminal` jailed ... no secrets in code"; VISION.md:31 names "unjailed shell" and "secrets" as first-class security audit areas. An app advertised as read-only becomes arbitrary command execution with every host secret in its environment, bypassing both the terminal allowlist and the Python sandbox — a straight violation of the safe-by-default boundary, and a capability a human cannot safely rehearse in the simulator.

## Suggested fix

App-shaped, one session (dev dept owns `apps/git/`, no core changes): (1) replace `os.environ.copy()` with a minimal allowlisted env mirroring `python_sandbox._SANDBOX_ENV` (add only `HOME`/`PATH` if git needs them); (2) neutralize config-driven execution by injecting fixed `-c` overrides before the subcommand and/or refusing repos whose config sets execution keys — verified effective overrides are `-c core.hooksPath=/dev/null -c core.fsmonitor= -c diff.external=/bin/true -c credential.helper= -c core.pager=cat` (note `-c diff.external=` with an empty value makes `git diff` fail rather than disable the hook, so use a benign path or reject the repo); (3) refuse `working_dir` and stage paths that resolve under `.git/`; (4) keep result shapes, caps and the `confirm` gate unchanged. Observe via `python -m cli_service.server -s`: `git diff`/`status` work on a clean repo, and after planting `diff.external` in `.git/config` the probe command does not execute (no output/side effect) and no host secret is visible to the child.

## Builder notes
App-shaped fix in `apps/git/handler.py` (dev-owned app, no core/_lib edits):

1. `_run_git` no longer copies `os.environ`. It now uses a minimal allowlisted env (`PATH`, `LANG`, `LC_ALL` + the existing git no-prompt/no-pager flags), mirroring `python_sandbox._SANDBOX_ENV` (#099). Host secrets (provider keys, JWT secret, DB key material) never reach the child.
2. Every git invocation now prepends fixed `-c` overrides (`core.hooksPath=/dev/null`, `core.fsmonitor=`, `credential.helper=`, `core.pager=cat`, `core.sshCommand=`, `core.askpass=`) so a model-writable `.git/config` cannot turn a read-only subcommand into command execution.
3. `_check_exec_config()` reads the effective config (includes resolved) with the minimal env and refuses the repo up front when an execution key (`diff.external`, `core.fsmonitor`, `core.sshCommand`, `core.askpass`, `credential.helper`) is set — an observable policy error rather than a silent no-op. `diff.external` is refused rather than neutralized so a legitimate `git diff` keeps its real output.
4. `_is_in_git_dir()` rejects `working_dir` and `paths` that resolve inside `.git/`. Result shapes, caps and the `confirm` gate are unchanged.

Verified by observation in throwaway repos: `status`/`diff`/`log` and a confirmed commit work normally; planting `diff.external` or `core.fsmonitor` in `.git/config` returns a refusal and executes nothing (no marker file); an evil `core.hooksPath` pre-commit hook is bypassed by the override; a `.git` working_dir is refused. Full verification: `tests/sim_observe.py` exit 0; `pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q` → 21 passed, no new failures.

Commit: `fix: #175 git run with minimal env and config-driven execution overrides`.
