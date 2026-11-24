# [P1] terminal allowlists `date` but leaves its `-f` / `--file` file operand unconfined (FS-jail escape)

- Status: done
- Area: security
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `apps/terminal/handler.py:14` — `ALLOWED_BINARIES = {"echo", "ls", "pwd", "cat", "date", "whoami", "uname"}`
  - `apps/terminal/handler.py:16` — `_FS_ARG_BINARIES = {"cat", "ls"}` (does not include `date`)
  - `apps/terminal/handler.py:55-93` — `_confined_argv`; early return at `:70-72` skips confinement for every binary outside `_FS_ARG_BINARIES`
  - `apps/terminal/handler.py:75-92` — confinement loop that resolves path operands through `resolve_fs_path` applies only to `cat`/`ls`

## Problem

`date` is an allowlisted terminal binary, but because it is missing from
`_FS_ARG_BINARIES`, none of its arguments are passed through
`resolve_fs_path`:

```python
# apps/terminal/handler.py:16
_FS_ARG_BINARIES = {"cat", "ls"}

# :70-72 (inside _confined_argv)
binary = argv[0]
if binary not in _FS_ARG_BINARIES:
    return argv, None, cwd          # unconfined argv, including file operands
```

GNU `date` accepts `-f FILE` / `--file=FILE` ("read dates from FILE"). Each
line of that file that is not a date is echoed to **stderr** as
`date: invalid date '<line>'`, so an attacker-chosen host file is read and
its contents returned to the agent. The `--file=...` form additionally slips
past the not-a-path check at `:76` because it starts with `-`.

Verified live on current `main` with `execute_command(cmd, app_config={})`
(jail roots = process cwd + temp dir):

```
date -f /etc/hostname      -> success=True, exit=1, stderr="date: invalid date 'Automation'\n"
date --file=/etc/passwd    -> stderr="date: invalid date 'root:x:0:0:root:/root:/bin/bash'\n...'daemon:x:1:1:...'\n..."
cat  /etc/hostname         -> success=False, "Filesystem confinement: Path access denied..."
date                       -> success=True, exit=0, stdout="Tue Nov 24 ... 2026\n"
```

So the path jail introduced for `cat`/`ls` is bypassable through a different
allowlisted binary, leaking `/etc/*`, dotfiles, or token files into a tab and
then the rebuilt agent context. This is not #002/#069/#070 (those fixed
`shell=True`, the allowlist, and `cat`/`ls` confinement but never enumerated
file-taking *options* of the other allowlisted binaries), not #013 (those are
the dedicated fs apps), and not #177 (a scanner glob escape).

## Why it matters (vision link)

VISION.md:26-27 "Safe by default: `terminal` jailed ... no secrets in code";
VISION.md:31 lists "unjailed shell" and "secrets" as first-class audit areas.
An app advertised as jailed reads arbitrary host files and returns their
contents into agent-visible context, defeating the boundary every other app
honors. VISION.md:22-23 also requires a human driving the simulator to see
what the agent sees — here a `date -f` probe quietly succeeds where the
equivalent `cat` probe is denied.

## Suggested fix

App-shaped, one session, dev dept owns `apps/terminal/`:

1. Reject `date` invocations carrying `-f`, `--file`, or any `--file*` option
   in `_validate_and_tokenize_command` / `_confined_argv` with an observable
   policy error (`date`'s legitimate use needs no file operand). Dropping
   `date` from `ALLOWED_BINARIES` is an acceptable simpler alternative.
2. As defense in depth, generalize path confinement beyond a binary-name set
   so any allowlisted binary option that names a file is resolved through
   `resolve_fs_path` before `subprocess.run`.
3. Keep the result/`past_action_summary` shapes unchanged. Observe via
   `python -m cli_service.server -s`: plain `date` still works, while
   `date -f /etc/passwd` returns a policy error with no file content in
   `stdout`/`stderr`.

## Builder notes

Fixed on `build/test` with an app-local change only (`apps/terminal/handler.py`);
no core, `sim_agent_service/`, `apps/_lib/`, `api_service/`, `endpoint/`,
README/BATCH-QUEUE/queue edits.

- Added `_date_reads_file_operand(argv)` and rejected such invocations in
  `_validate_and_tokenize_command` before `subprocess.run`. It catches `-f`,
  `-fPATH`, short clusters containing `f` (e.g. `-uf`), `--file`, `--file=PATH`
  and unique long-option abbreviations (`--fi`, `--fil`). File operands have no
  legitimate use for `date`, so refusing them closes the escape without
  changing any result/`past_action_summary` shape.
- Observed directly via `execute_command(..., app_config={})`: plain `date`,
  `date -u`, `date +%Y` and `date -d 2026-01-01` still succeed with normal
  stdout; `date -f /etc/passwd`, `date --file=/etc/hostname`, `date
  -uf/etc/passwd` and `date --fi /etc/passwd` all return `success=False` with
  the policy error and empty stdout/stderr — no file content leaks.
- Verified: `python3 tests/sim_observe.py` exits 0; `python3 -m pytest
  tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q`
  → 21 passed, no new failures.

Commit: `fix: #179 reject terminal date file operands (FS-jail escape)`.
