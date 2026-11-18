# Proposal: `test_selector` (dev)

Status: accepted by gate (2026-11-17) — built by dept/dev and merged to main by gate (2026-11-18); live in `apps/test_selector/`, queued in `queues/dev.md` and `BATCH-QUEUE.md`. See `proposals/README.md`.

## Purpose (the weakness)
The coding loop has strong location and verification apps: `code_grep`/
`code_outline` find and describe code, `edit_file`/`patch_apply` change it,
`text_diff` shows the diff, and `test_report` parses test output. But the step
**between an edit and a test run** is missing: nothing answers *"which tests
should I run for this change?"*. Agents therefore:

1. **Run the whole suite on every edit** — noisy and slow, and the raw log
   floods the per-turn context (VISION.md auditor lens #3, waste).
2. **Guess the test file by name and miss indirect tests** — a test that
   imports the changed module but lives elsewhere is never selected, so a
   green run gives false confidence.
3. **Lose the file→test mapping across turns** — context is rebuilt every turn,
   so the same file/test relationship is reconstructed ad hoc each time.

`test_selector` is a read-only, deterministic **change→test mapper**: given a
list of changed paths (e.g. from `git diff --name-only` or `text_diff`) and an
optional path-guarded working dir, it scans for test files (`test_*.py`,
`*_test.py`, under `tests/`/`spec/`) and maps each changed source to candidate
tests by (a) naming convention, (b) same-directory placement, and (c) import /
module-stem references found inside the test file. It emits capped rows with
reasons, a ready-to-paste test command, and an `unmapped_sources` list so gaps
are visible. It does **not** execute anything — the agent runs the selected
tests via `terminal`/`python_sandbox` and feeds output to `test_report`. Stdlib
`os.walk` + `re` + path_guard, tab-state, fully observable in the simulator.
Distinct from `code_outline` (structure/imports) and `test_report` (parses a
finished log).

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "test_selector",
    "name": "Test Selector",
    "description": (
        "Read-only change-to-test mapper: map changed source paths to candidate "
        "test files by naming convention, placement and import references; emit "
        "capped rows with reasons, a ready-to-paste test command and an "
        "unmapped-sources list. Path-guarded, stdlib-only, no execution."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧪",
    "parameters": [
        {"name": "op", "type": "string", "description": "map|scan|clear (default map).", "required": False, "default": "map", "enum": ["map", "scan", "clear"]},
        {"name": "paths", "type": "list", "description": "Changed source paths (relative to working_dir), e.g. git diff --name-only output.", "required": False},
        {"name": "working_dir", "type": "string", "description": "Path-guarded base dir to scan (default runner working_dir).", "required": False, "default": ""},
        {"name": "patterns", "type": "list", "description": "Test filename patterns; default ['test_*.py', '*_test.py'].", "required": False},
        {"name": "import_hints", "type": "boolean", "description": "Read candidate tests and match import/module-stem references (default true).", "required": False, "default": True},
        {"name": "max_files", "type": "integer", "description": "Max files scanned (1-500).", "required": False, "default": 200},
        {"name": "max_tests_per_source", "type": "integer", "description": "Max candidate tests per changed source (1-20).", "required": False, "default": 8},
        {"name": "max_chars", "type": "integer", "description": "Per path/command char cap (max 2000).", "required": False, "default": 600},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a scan/mapping completed (unmapped sources still success).", "required": True},
        {"name": "tests", "type": "list", "description": "Capped [{path, reasons, sources}] candidate test rows.", "required": False},
        {"name": "test_paths", "type": "list", "description": "Capped deduplicated test paths, ready to paste.", "required": False},
        {"name": "command_hint", "type": "string", "description": "Capped ready-to-paste command, e.g. 'python -m pytest -q <paths>'.", "required": False},
        {"name": "unmapped_sources", "type": "list", "description": "Changed sources with no candidate test.", "required": False},
        {"name": "source_count", "type": "integer", "description": "Number of changed sources considered.", "required": False},
        {"name": "test_count", "type": "integer", "description": "Number of candidate tests found.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/tests/paths were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty paths, path-guard denial or scan failure.", "required": False},
    ],
    "config_schema": [
        {"name": "max_files", "type": "integer", "label": "Max Files", "description": "Maximum files scanned (1-500).", "required": False, "default": 200},
        {"name": "max_tests_per_source", "type": "integer", "label": "Max Tests Per Source", "description": "Maximum candidate tests per source (1-20).", "required": False, "default": 8},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per path/command char cap (max 2000).", "required": False, "default": 600},
    ],
}
```

## Handler plan (`handler.py`)
- Class `TestSelectorHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`path_guard`,
  `interface`, `output`). No cross-app imports, no core edits, no execution.
- **Input/guard:** resolve `working_dir` via `apps/_lib/path_guard.resolve_fs_path`;
  anchor relative `paths` there and reject anything resolving outside the
  allowed roots with a clean `success=False` error. Cap files at `max_files`.
  `op=scan` lists candidate tests only; `op=map` requires `paths`.
- **Scan:** `os.walk` the working dir (skip `.git`, hidden dirs, cap
  dirs/files), collect files matching any `pattern` or under a `tests/`/`spec/`
  component; cap total. `fnmatch` the patterns.
- **Map per changed source:** compute `stem` (filename without extension) and
  `dir`. A candidate test earns reasons: `name` (`test_<stem>.py` or
  `<stem>_test.py`), `placement` (same directory as the source), and `import`
  (when `import_hints`, read the capped test text and regex for
  `import <stem>` / `from ...<stem>... import` / a quoted path containing the
  stem). Skip binary/oversized test files. Dedupe; cap at
  `max_tests_per_source`.
- **Result:** aggregated `tests` rows with `reasons`+`sources`, deduplicated
  `test_paths`, a capped `command_hint` (`python -m pytest -q <paths>`), and
  `unmapped_sources` for changed files with no candidate. `success=True` even
  when some sources are unmapped (the gap is reported, not hidden). Echo into
  self-tab via `_update_tabs` under `_tab_label`; caps via `ctx.get_app_config`
  with in-action fallback (issue #107 trusted-key handling).
- **generate_interface:** `interface.build_interface` — header
  `[test_selector] (label)`, `Sources: N  Tests: M  Unmapped: K`, capped
  `<path> <- <source> [<reasons>]` rows, capped `Unmapped:` and `Run:` lines via
  `output.truncate_lines` (~50 lines). Empty hint: `execute with {"paths":
  ["myapp/calc.py"]}`.
- **get_action_summary:** `test_selector: sources=N tests=M unmapped=K`.
- **Safety:** read-only, deterministic, stdlib only; path-guarded reads, no
  shell/network/writes/execution, no secrets; bounded scan/output. No new shared
  helper (reuses `path_guard`/`interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `test_selector`.
2. Seed a working dir: `calc.py`, `test_calc.py` (imports `calc`), and
   `tests/test_indirect.py` (imports `calc.something`).
3. `{"open_app": "test_selector", "params": {}}` → READ header + "Not executed
   yet" hint.
4. `{"command": "execute", "app_id": "test_selector", "action": {"paths": ["calc.py"]}}`
   → READ `Sources: 1`, `test_calc.py` with reasons `name, import` and
   `tests/test_indirect.py` with reason `import`; `Run:` shows a pasteable
   `python -m pytest -q ...` command.
5. `{"paths": ["missing_module.py"]}` → READ `Tests: 0` and
   `Unmapped: missing_module.py` with `success=True` (gap visible, not hidden).
6. `{"paths": ["/etc/passwd"]}` → READ clean `success=False` path-guard denial.
7. `{"paths": ["calc.py"], "import_hints": false}` → READ candidate set drops
   the import-only `tests/test_indirect.py` row; `max_files=1` → READ
   `truncated=True`; `{"paths": []}` → READ clean `success=False` error.
8. `{"list_tabs": true}` → confirm `_update_tabs` kept a single selector tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **dev**
Rationale: it is the missing edge between dev's locate/edit apps and its
verification apps, beside `code_outline` (structure) and `test_report`
(result parsing) — path-guarded, stdlib-only, tab-state, no new shared helper.
Queue rank: **first in the dev queue** — dev is fully built/idle and this stops
agents running the whole suite on every edit or guessing the wrong test file,
keeping the coding loop's verification targeted and its context lean.
