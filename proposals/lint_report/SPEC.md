# Proposal: `lint_report` (dev)

Status: accepted by gate (2026-11-17) — built by dept/dev and merged to main by gate (2026-11-17); live in `apps/lint_report/`. See `proposals/README.md`.

## Purpose (the weakness)
The coding loop has a strong verification tail — `test_selector` picks tests,
`terminal`/`python_sandbox` run them, `test_report` parses test output,
`traceback_explain` diagnoses crashes, `secret_scan` gates safety and
`commit_message` writes the message. But there is no parser for **static-analysis
/ linter output** (`ruff`, `flake8`/`pycodestyle`, `mypy`, `pylint`, `eslint`).
Agents therefore:

1. **Drown in raw lint logs.** Running a linter via `terminal` dumps hundreds of
   lines into the per-turn context; the agent re-reads it each turn (VISION.md
   auditor lens #3, waste) and still miscounts errors.
2. **Miss the actionable rows.** Without `file:line:col: code — message`
   normalization, a warning buried in a mypy/pylint/ruff mix is skipped, and the
   agent has no `ok` flag to know whether the tree is clean before `git`.
3. **Have no lint counterpart to `test_report`.** `test_report` gives a green/
   red test gate; there is no equivalent correctness gate for static checks, so
   lint findings are improvised each run and often never make it into the fix.

`lint_report` is a read-only, deterministic **lint-log parser**: given capped
raw output (explicit `text` or a path-guarded log file) and an optional format
hint, it normalizes findings into `{file, line, col, code, severity, message}`
rows, groups them by severity with counts, emits an `ok` flag (based on a
configurable `fail_on` severity set), distinct-file list and a ready-to-paste
`read_from_file`/`code_grep` focus hint for the top finding. It does **not**
execute a linter — the agent runs one via `terminal`/`python_sandbox` and feeds
its output here, exactly as `test_report` consumes a test log. Stdlib `re` +
path_guard, tab-state, fully observable in the simulator. Distinct from
`test_report` (test output) and `secret_scan` (credential detection).

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "lint_report",
    "name": "Lint Report",
    "description": (
        "Read-only linter/static-analysis log parser: normalize capped raw "
        "output (explicit text or a path-guarded file) into {file, line, col, "
        "code, severity, message} findings grouped by severity with counts, an "
        "ok flag, distinct files and a ready-to-paste focus hint. No execution."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧹",
    "parameters": [
        {"name": "op", "type": "string", "description": "parse|clear (default parse).", "required": False, "default": "parse", "enum": ["parse", "clear"]},
        {"name": "text", "type": "string", "description": "Raw linter output (explicit/offline path).", "required": False},
        {"name": "path", "type": "string", "description": "Path-guarded log file to read (relative to working_dir).", "required": False},
        {"name": "working_dir", "type": "string", "description": "Path-guarded base dir for path (default runner working_dir).", "required": False, "default": ""},
        {"name": "format", "type": "string", "description": "auto|ruff|flake8|mypy|pylint|generic parser hint (default auto).", "required": False, "default": "auto", "enum": ["auto", "ruff", "flake8", "mypy", "pylint", "generic"]},
        {"name": "fail_on", "type": "list", "description": "Severities that make ok=false (default ['error']).", "required": False, "default": ["error"]},
        {"name": "max_findings", "type": "integer", "description": "Max findings returned (1-200).", "required": False, "default": 60},
        {"name": "max_files", "type": "integer", "description": "Max distinct files listed (1-100).", "required": False, "default": 40},
        {"name": "max_lines", "type": "integer", "description": "Max raw log lines scanned (1-2000).", "required": False, "default": 400},
        {"name": "max_chars", "type": "integer", "description": "Per log/message/path char cap (max 4000).", "required": False, "default": 600},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a parse completed (findings present still success).", "required": True},
        {"name": "ok", "type": "boolean", "description": "True when no finding has a severity in fail_on.", "required": False},
        {"name": "findings", "type": "list", "description": "Capped [{file, line, col, code, severity, message}] rows, sorted by severity then file/line.", "required": False},
        {"name": "total", "type": "integer", "description": "Total findings parsed (before cap).", "required": False},
        {"name": "by_severity", "type": "object", "description": "Counts per severity, e.g. {error: 2, warning: 1, info: 0}.", "required": False},
        {"name": "files", "type": "list", "description": "Capped distinct file paths with findings.", "required": False},
        {"name": "top_hint", "type": "string", "description": "Ready-to-paste read_from_file/code_grep params for the top finding.", "required": False},
        {"name": "format_used", "type": "string", "description": "Format actually parsed (auto-detected when format=auto).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when lines/findings/files/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty input, path-guard denial or unreadable file.", "required": False},
    ],
    "config_schema": [
        {"name": "max_findings", "type": "integer", "label": "Max Findings", "description": "Maximum findings returned (1-200).", "required": False, "default": 60},
        {"name": "max_files", "type": "integer", "label": "Max Files", "description": "Maximum distinct files listed (1-100).", "required": False, "default": 40},
        {"name": "max_lines", "type": "integer", "label": "Max Lines", "description": "Maximum raw log lines scanned (1-2000).", "required": False, "default": 400},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per log/message/path char cap (max 4000).", "required": False, "default": 600},
    ],
}
```

## Handler plan (`handler.py`)
- Class `LintReportHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`path_guard`,
  `interface`, `output`). No cross-app imports, no core edits, no execution.
- **Input/guard:** take `text` or read `path` via
  `apps/_lib/path_guard.resolve_fs_path` anchored at `working_dir`
  (`expect="file"`, `must_exist=True`); cap file size and raw lines at
  `max_lines`, decode with `errors="replace"`, strip NUL bytes. `op=clear`
  drops the last report (tab-authoritative). Harness keys trusted/injected
  (#107); caps via `ctx.get_app_config` with in-action fallback.
- **Parsing:** detect format when `format=auto` by line shape; then normalize
  each line into a finding:
  - `ruff`/`flake8`: `path:line:col: CODE message` (code → severity map:
    `E`/`F` → error, `W` → warning, `C` → convention, `I` → info; prefixes
    configurable at dispatch time via `fail_on` mapping);
  - `mypy`: `path:line: error|warning|note: message  [code]`;
  - `pylint`: `path:line:col: ERROR|WARNING|INFO|CONVENTION|REFACTOR: message (symbol)`;
  - `generic` fallback: `path:line[:col]: message` (severity from keyword).
  Cap `file`/`message` at `max_chars`; skip unparseable/blank/summary lines.
  Dedupe identical `{file, line, col, code, message}` rows, sort by severity
  rank (error > warning > convention > refactor > info) then file/line.
- **Result:** `by_severity` counts, distinct capped `files`, `ok = not any(
  severity in fail_on )`, and a capped `top_hint` (`{"path": "<file>",
  "start_line": <line>}` sketch for `read_from_file`, plus a `code_grep`
  params sketch). Cap findings at `max_findings`. Echo the last result into
  this app's own tab via `_update_tabs` under `_tab_label` so a human can read
  it after the context rebuild.
- **generate_interface:** `interface.build_interface` — header
  `[lint_report] (label)`, `OK: true/false  Findings: N (E/W/C/I)`,
  capped numbered `<file>:<line>:<col> [CODE] <message>` rows and a `Top:`
  hint via `output.truncate_lines` (~50 lines). Empty hint: `execute with
  {"text": "<linter output>"}` or `{"path": "lint.log"}`.
- **get_action_summary:** `lint_report: ok=<bool> findings=N (E/W/I)`.
- **Safety:** read-only, deterministic, stdlib only (`re`, `os` via
  path_guard); path-guarded file reads, no shell/network/writes/execution, no
  secrets, bounded scan/output. No new shared helper (reuses
  `path_guard`/`interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `lint_report`.
2. `{"open_app": "lint_report", "params": {}}` → READ header + "Not executed
   yet" hint.
3. Feed sample ruff text:
   `{"command": "execute", "app_id": "lint_report", "action": {"text": "a.py:3:1: F401 unused import os\na.py:9:5: E501 line too long\nb.py:2:1: W291 trailing whitespace"}}`
   → READ `OK: false`, `Findings: 3 (E=1/W=1/I=0...)`, ordered rows with
   `file:line:col [CODE]` and a `Top:` focus hint.
4. Feed mypy text `c.py:4: error: Incompatible types [assignment]` and pylint
   text `d.py:7:12: WARNING: Unused argument (unused-argument)` → READ rows
   normalized with proper `severity`/`code` and `format_used=auto`.
5. Write a `lint.log` in the working dir and `{"path": "lint.log"}` → READ the
   same parsed rows from the file; `{"path": "/etc/passwd"}` → READ clean
   `success=False` path-guard denial.
6. `{"text": "...", "fail_on": ["error", "warning"]}` → READ `ok=false` even
   with only warnings; with `fail_on: []` → READ `ok=true` when no errors.
7. `{"text": "garbage with no findings"}` → READ `Findings: 0`, `ok=true`;
   `{"text": ""}` → READ clean `success=False` error; `max_findings=1` →
   READ `truncated=True`.
8. `{"op": "clear"}` → READ cleared state; `{"list_tabs": true}` → confirm
   `_update_tabs` kept a single report tab; `{"close_tab": "<id>"}` → close loop.

## Owning dept: **dev**
Rationale: it is the static-analysis verification gate of the coding loop,
beside `test_report` (test output) and `secret_scan` (safety) — path-guarded,
stdlib-only, tab-state, no new shared helper. Queue rank: **second in the dev
queue**, behind the pending `test_selector`: `test_selector` decides *which*
tests to run and `test_report` reads test output, while this reads linter output
so the coding loop ends with both a correctness gate and a static-analysis gate
before `git`. Does not execute a linter.
