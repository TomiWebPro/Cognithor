# [P1] terminal `date -r` / `--reference` reads arbitrary host file metadata past the FS jail

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `apps/terminal/handler.py:13-16` (`date` is in `ALLOWED_BINARIES`; only `cat`/`ls` are in `_FS_ARG_BINARIES`)
  - `apps/terminal/handler.py:27-44` (`_date_reads_file_operand` blocks only `-f` / `--file[=…]`)
  - `apps/terminal/handler.py:95-97` (`_confined_argv` returns `date` argv unchanged — no `resolve_fs_path` on its operands)
  - `apps/terminal/handler.py:169-178` (`subprocess.run` executes that unconfined argv)

## Problem

Issue #179 hardened GNU `date`'s `-f/--file=FILE` read option, but `date` has a second file operand, `-r` / `--reference=FILE`, which stats an arbitrary path and prints its modification time. `date` is allowlisted but is *not* in `_FS_ARG_BINARIES`, so its arguments never pass through the shared path guard; `_date_reads_file_operand` looks only for short options containing `f` and long options beginning with `f`, so `--reference=…` bypasses it entirely.

Verified on this box from a directory outside any host file's jail:

```
$ date -r /etc/hostname
Wed Oct  7 01:06:06 AM CEST 2026
$ date --reference=/etc/hostname
Wed Oct  7 01:06:06 AM CEST 2026
$ date -f /etc/hostname          # the #179-guarded form is rejected
date: invalid date 'Automation'
```

With `shell=False` and no metacharacters, `{"command": "date -r /etc/shadow"}` (or `data/cognithor.db`) is accepted and executed. The agent gets a reliable existence + mtime oracle for any service-readable path outside the allowed roots, with `success: True` and no policy error in the tab. It is the same jail-escape class #179 fixed, via a different option name.

## Why it matters (vision link)

`VISION.md:26-27` requires safe-by-default apps and `VISION.md:31` names the "unjailed shell" as the first security audit lens. The terminal's filesystem jail is supposed to be enforced by `apps/_lib/path_guard.py` on every file-touching operand; an allowlisted binary that stats host paths defeats that boundary (and can fingerprint the service DB named in open #182). `VISION.md:22-23` requires the human simulator to be safe to step through, which this hidden read violates.

## Suggested fix

App-shaped, dev dept owns `apps/terminal/` — no core or `_lib` edits.

1. Extend `_date_reads_file_operand` (`:27-44`) to refuse any short option whose flag set contains `r` and any long option beginning `r` (`--reference`, unique abbreviations), returning the existing observable policy error. `date` needs no file operand for legitimate clock reads, so refusing is simpler than confining.
2. Do not just add `date` to `_FS_ARG_BINARIES` without care: that helper treats every non-option argument as a path, so `date +%s` format strings would be wrongly rejected. If confinement is preferred instead, resolve only the `-r`/`--reference=` operand through `resolve_fs_path` before execution.
3. Keep the allowlist, metacharacter rejection, command/arg caps, output truncation and timeout clamp unchanged.
4. Observe via `python -m cli_service.server -s`: `date`, `date -u` still work; `date -r <outside-root path>` and `date --reference=<path>` return a visible policy error and no stat occurs.

## Builder notes

Fix-dept run on `build/test` (newest-first tail attack; synced with
`origin/main` — "Already up to date", no conflict). Took the highest-numbered
open issue (#238). No other newest-first run was active; oldest-first runs
(fix-a P1, fix-c P2) cannot reach this tail. Did not touch `apps/_lib/`,
`core/`, `sim_agent_service/`, `api_service/`, `endpoint/`, README.md,
BATCH-QUEUE.md or `queues/`.

App-shaped fix confined to `apps/terminal/handler.py` (suggested fix step 1):
- `_date_reads_file_operand` now refuses both file-reading `date` options:
  short clusters containing `r` (as well as the existing `f`) and long
  options beginning with `r` (covers `--reference` and unique abbreviations
  `--re`/`--ref`/`--refer`/...). `--rfc-*` is explicitly exempted because it
  is an output-format family, not a file operand, so legitimate clock reads
  keep working. The policy error message now names both forms.
- `date` was NOT added to `_FS_ARG_BINARIES` (step 2) — that helper treats
  every non-option arg as a path and would wrongly reject `date +%s` format
  strings. Allowlist, metacharacter rejection, arg/command caps, output
  truncation and timeout clamp are unchanged (step 3).

Observation (observe, don't assert wording) via the simulator dispatch path
(`tests/app_check.py` helpers) and direct handler calls (step 4):
- `date`, `date -u`, `date +%s`, `date --rfc-3339=seconds` → success, exit 0,
  normal clock output — legitimate reads still work.
- `date -r /etc/hostname`, `date --reference=/etc/hostname`,
  `date --ref=/etc/hostname`, `date -ur /etc/hostname`, `date -f /etc/hostname`
  → success=False, exit=-1, empty stdout and a visible policy error
  (`... file operand (-f/--file or -r/--reference) is not allowed ...`) in the
  tab interface. No stat/file read occurs.

Required verification:
- `python3 tests/sim_observe.py` → EXIT=0 (baseline EXIT=0).
- `python3 -m pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q`
  → 22 passed (baseline 22 passed) — no new failures.

Code fix + this status flip are one commit: `fix: 238 terminal date reference jail escape`.

