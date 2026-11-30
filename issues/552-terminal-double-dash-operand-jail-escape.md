# [P0] `cat -- -../..` operands skip the filesystem jail: read outside allowed roots under default `mode=safe`

- Status: done
- Area: security
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `apps/terminal/handler.py:297-330` — `_confined_argv()`; offending branch at `:312-316` (every arg starting with `-` is passed through unguarded)
  - `apps/terminal/handler.py:58` — `_FORBIDDEN_CHARS = re.compile(r"[;|&><`$(){}\\]|\n|\r")` — `-` is not forbidden
  - `apps/terminal/handler.py:210-263` — `_validate_and_tokenize_command()`; `shlex.split` at `:226`, no special handling of `--`
  - `apps/terminal/handler.py:34` — `DEFAULT_ALLOWED_BINARIES` includes `cat` and `ls`; `:36` — `_FS_ARG_BINARIES = {"cat", "ls"}`
  - `apps/terminal/handler.py:389-399` — `_confined_argv()` called on the non-shell path; `:406-415` — `subprocess.run(argv, cwd=workspace)` executes the unconfined argv
  - `apps/write_to_file/handler.py:110-112` — `os.makedirs(dir_path, exist_ok=True)` lets the agent create the dash-prefixed directory needed to weaponize this
  - `apps/_lib/path_guard.py:74-90` — `resolve_fs_path()` correctly rejects `..` escapes, but is never called on `-`-prefixed args

## Problem

`_confined_argv()` assumes any argument beginning with `-` is a flag and never a path:

```python
# apps/terminal/handler.py:311-330
confined = [argv[0]]
for arg in argv[1:]:
    if arg.startswith("-") or arg == "-":
        # Options/stdin markers are not paths; cat/ls treat them as flags.
        confined.append(arg)
        continue
    ...
    resolved = resolve_fs_path(candidate, app_config=app_config, ...)
    confined.append(resolved)
```

That assumption is false for the two allowlisted path-taking binaries. GNU `cat` and `ls` treat every argument after the `--` end-of-options marker as an **operand**, even one starting with `-`. `--` itself starts with `-`, so it is passed through, and so is the dash-prefixed operand that follows. Neither `_FORBIDDEN_CHARS` nor the tokenizer rejects `-`, so the pair reaches `subprocess.run()` unchecked.

Observed on this checkout (default `mode=safe`, `sandbox_filesystem=True`, single allowed root `/tmp/opencode/jailrepro/jail`, secret at `/tmp/opencode/jailrepro/secret.txt`):

```
cat ../../secret.txt
  success: False | sandbox: True | mode: safe
  error: "Filesystem confinement: Path access denied: '.../jail/../../secret.txt' resolves outside allowed roots [...]"
  stdout: ''

cat -- -../../../secret.txt
  success: True | sandbox: True | mode: safe
  error: None
  stdout: 'TOPSECRET-OUTSIDE-JAIL'
```

The only prerequisite is a directory whose name begins with `-` inside the jail. The agent can create it itself with an in-jail write: `write_to_file(filePath="<jail>/-../placeholder", content="x")` returns `success: True` and `os.makedirs` creates `<jail>/-..`. This was also observed directly on this checkout.

In the default workspace (repo root) the same trick reaches `data/cognithor.db` / `endpoint_config.json` — the JWT signing secret and password hashes that other apps explicitly deny-list — while the result tab still advertises `"sandbox": true`.

## Why it matters (vision link)

`VISION.md:26-27` — "Safe by default: `terminal` jailed … no secrets in code." `VISION.md:31` — "Security: unjailed shell, unbounded fetch, missing timeouts, secrets." This is a complete **read-side jail escape under the default safe policy**, reachable with two already-installed apps and no config changes. The misleading `sandbox: true` makes it worse: the agent and a human observer are told the call was confined when it was not.

## Suggested fix

App-local, `apps/terminal/handler.py` only (no frozen-core or `apps/_lib/` edit):

1. In `_confined_argv()` (`:312`), track an `end_of_options` flag. Append `--` as-is and set the flag; after it, treat **every** token as a path operand — do not skip it merely because it starts with `-`.
2. Resolve post-`--` operands relative to `cwd` via `resolve_fs_path(..., allow_missing_leaf=True)` and append the returned absolute real path, so a `-`-prefixed operand is handed to `cat`/`ls` as an in-jail absolute path (a leading `-` on an absolute path cannot be parsed as an option).
3. Optional defense in depth: reject any operand containing a `..` component and surface the usual `Filesystem confinement: ...` error, matching the other refusal paths.
4. Verify by observation, not assertion (agent.md testing rule 1): in `python -m cli_service.server -s`, create `<root>/-../x` with `write_to_file`, then execute `{"command": "cat -- -../../../outside.txt"}` and READ the context — it must show the standard confinement error, not file contents. Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes

Fixed app-locally in `apps/terminal/handler.py` (dev-owned app; no core/`_lib`
edit).

- `_confined_argv()` now tracks the `--` end-of-options marker. Before the
  marker, `-`-prefixed tokens stay flags (and bare `-` stays a stdin marker);
  the `--` token itself is appended and flips `end_of_options`.
- After the marker, **every** token is treated as a path operand even when it
  starts with `-`: it is resolved relative to the confined cwd via
  `resolve_fs_path(..., allow_missing_leaf=True)` and replaced by the absolute
  real path. `cat`/`ls` therefore receive an in-jail absolute path, which cannot
  be parsed as an option, and an escaping operand fails the shared containment
  check with the usual `Filesystem confinement: ...` error.
- Legitimate behavior is preserved: `ls -1` still passes its flag, `cat --
  plain.txt` still reads, and `cat -- -dash.txt` reads a dash-named in-jail
  file (as an operand, not a flag).
- Collateral: updated the stale `_cap_output(result.stdout)` call in
  `tests/test_apps_subprocess_output_buffered_before_cap_baseline.py` to the
  current 2-arg signature (`max_chars=4000`), as noted in the handoff.

Evidence (temp jail with an agent-creatable in-jail `-..` directory and a
sibling secret): pre-fix `cat -- -../../../secret.txt` returned
`success=true`, `stdout="TOPSECRET-OUTSIDE-JAIL"`, `sandbox=true`; post-fix the
same call returns `success=false` with `Filesystem confinement: Path access
denied ...` and empty stdout, while `cat ../../secret.txt` is denied the same
way and `cat -- -dash.txt` (inside jail) still prints its contents.

Tests: `tests/test_apps_terminal_dashdash_jail_fix.py` (new regression);
`tests/test_apps_terminal.py` unchanged and passing. The other
`tests/test_apps_terminal_*_baseline.py` failures are pre-existing at
`c4f8a6b` (verified with a detached worktree: identical 18-failure set before
and after this change).

Commit: the single `fix: 552 ...` commit on `p0/secret` that contains this note
(`git log -1 --format=%h -- issues/552-terminal-double-dash-operand-jail-escape.md`).


