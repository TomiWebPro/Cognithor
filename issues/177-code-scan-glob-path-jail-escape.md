# [P1] code_scan / code_gate glob `..` escapes the FS jail and reads arbitrary host files

- Status: done
- Area: security
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `apps/code_scan/handler.py:287-306` (`_glob_anchor` splits at the first metacharacter; `..` lands in `rel`)
  - `apps/code_scan/handler.py:307-334` (`_collect_paths`: jail check on `anchor` only; `glob.glob` on `root/rel`; `add()` has no containment check)
  - `apps/code_scan/handler.py:542-556` (`_secret_lines` opens every collected path with raw `open(fp, "rb")`)
  - `apps/code_gate/handler.py:147-171` (`_collect_py`: identical unchecked `add()` + `glob.glob` pattern)

## Problem
Both scanners validate the non-glob anchor with `resolve_fs_path` but never validate the paths that `glob.glob` returns:

```python
# apps/code_scan/handler.py:326-334
if _has_magic(cand):
    anchor, rel = _glob_anchor(cand)
    root = resolve_fs_path(anchor, app_config=cfg, default=base, must_exist=True, expect="dir")
    for fp in sorted(glob.glob(os.path.join(root, rel), recursive=True), ...):
        add(fp)        # :317-319 — os.path.normpath + isfile only, no realpath/commonpath check
```

`_glob_anchor` splits at the **first** glob metacharacter, so every `..` segment placed after it stays inside `rel` and is handed straight to `glob.glob`. With the default `working_dir="."`, a pattern like `**/../../../etc/hostname` resolves outside all allowed roots and is appended to the scan set; `_secret_lines` then reads it with a plain `open()` and returns its contents into the agent context.

Verified on current `main` (no config overrides, `base="."`):
- `_collect_paths(["**/../../../etc/hostname"], {}, ".", [])` → `['/etc/hostname']`
- `_secret_lines({"path": "**/../../../etc/hostname"}, {})` → content of `/etc/hostname` delivered to the scanner
- `code_gate._collect_py(["**/../../../etc/hostname"], {}, ".")[0]` → `['/etc/hostname']`

Other scanners already show the intended pattern: `apps/test_coverage_map/handler.py:171` and `apps/change_impact/handler.py:255` apply `_within(os.path.realpath(fp), root)` per discovered file. #141 only duplicated the anchor helper into `_lib`, #136 fixed broken-symlink leaves in the shared guard, and #162 fixed the walk cap — none of them covers this unchecked glob-result escape in `code_scan` / `code_gate`.

## Why it matters (vision link)
VISION.md:26-27 "Safe by default: `terminal` jailed ... safe by default" and VISION.md:31 security lens ("unjailed shell ... secrets"); VISION.md:35 "vision breaks: ... anything a human can't observe via the simulator". A model-supplied pattern lets the agent read any host file the service user can reach (SSH keys, token files, `/etc/*`) and surface redacted excerpts in its tabs, defeating the FS jail every other app honors.

## Suggested fix
App-local fixes (gate owns `_lib/`, so keep this inside the two app dirs unless a proposal is filed):
1. In `code_scan._collect_paths.add()` and `code_gate._collect_py.add()`, validate each discovered file against the configured allowed roots before appending: `resolve_fs_path(fp, app_config=cfg, default=base, expect="file", must_exist=True)` (or `os.path.commonpath([os.path.realpath(fp), *roots])`), and ignore/issue-row anything outside. Reject `..` segments in `rel` outright as the simpler belt-and-braces check.
2. Emit a denial into the existing `issues` list so the refusal and the attempted pattern are observable in the tab.
3. Observe in `python -m cli_service.server -s`: a normal `src/**/*.py` glob still scans the same files; the `../..` pattern yields a path-outside-root issue and **no** file content, in both apps.

## Builder notes

Fixed on `build/test` with app-local changes in `apps/code_scan/handler.py`
and `apps/code_gate/handler.py` only; no core, `sim_agent_service/`,
`apps/_lib/`, `api_service/`, `endpoint/`, README/BATCH-QUEUE/queue edits.

- Both `_collect_paths` (code_scan) and `_collect_py` (code_gate) now reject a
  glob relative segment containing `..` outright (emitting an observable
  `issues` row with the attempted pattern) and re-validate **every** discovered
  file through `resolve_fs_path(..., must_exist=True, expect="file")` before
  appending it. This closes both the direct `../..` glob escape and symlinked
  leaves, without changing result shapes, caps or the os.walk branch.
- Observed directly: normal `apps/code_scan/*.py` glob still returns the same
  2 files with no issues in both apps; `**/../../../etc/hostname` now returns
  zero files and one denial row in each, and `code_scan._secret_lines` on that
  pattern returns `([], [denial])` — no `/etc/hostname` content.
- Verified: `python3 tests/sim_observe.py` exits 0; `python3 -m pytest
  tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q`
  → 21 passed, no new failures.

Commit: `fix: #177 re-validate scanner glob results against FS jail`.

