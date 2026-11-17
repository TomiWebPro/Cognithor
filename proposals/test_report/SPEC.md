# Proposal: `test_report` (dev)

Status: accepted by gate (2026-11-17) — built by dept/dev and merged to main by gate (2026-11-17); live in `apps/test_report/`. See `proposals/README.md`.

## Purpose (the weakness)
The coding loop is `list_directory` → `code_grep`/`code_outline` →
`read_from_file` → `edit_file`/`patch_apply` → `text_diff` →
`terminal`/`python_sandbox` → `git`. Verification is the last, and weakest,
step: `terminal` and `python_sandbox` dump raw stdout/stderr into a tab and the
agent must eyeball it each turn. There is no structured answer to "did my edit
break anything?", so agents:

1. **Misread raw output** — a wall of pytest/unittest/go test lines is easy to
   skim incorrectly; a `FAILED` buried mid-log can be shipped as success.
2. **Lose the result across turns** — context is rebuilt every turn and past-
   actions is a rolling log, so the pass/fail picture is reconstructed from
   scratch or simply assumed.
3. **Have no compact stop signal** — there is no `ok` boolean or failing-test
   list to gate the next edit/commit on; the loop either stops too early or
   keeps patching already-green tests.

`test_report` is a read-only **test-log parser**: given explicit log `text` (or
a path-guarded log file), it extracts pass/fail/error/skip counts and a capped
list of failing tests with reasons and short snippets, and renders one compact
summary with an `ok` flag. It does **not** run tests — the agent runs them via
`terminal`/`python_sandbox` and feeds the output here — so it is pure stdlib
parsing, path-guarded, bounded, and fully human-observable in the simulator.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "test_report",
    "name": "Test Report",
    "description": (
        "Read-only parser for test-command output: extract passed/failed/error/"
        "skipped counts and a capped failing-test list with reasons and "
        "snippets, plus an ok flag. Input is explicit text or a path-guarded "
        "log file; no code execution."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧪",
    "parameters": [
        {"name": "text", "type": "string", "description": "Explicit test log text (takes priority over path).", "required": False},
        {"name": "path", "type": "string", "description": "Path-guarded file containing test log output (used when text is absent).", "required": False, "default": ""},
        {"name": "max_failures", "type": "integer", "description": "Max failing-test rows retained (max 30).", "required": False, "default": 12},
        {"name": "max_snippet_chars", "type": "integer", "description": "Chars per failure snippet (max 1000).", "required": False, "default": 300},
        {"name": "max_chars", "type": "integer", "description": "Total parsed text cap (max 20000).", "required": False, "default": 8000},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a test log was parsed.", "required": True},
        {"name": "passed", "type": "integer", "description": "Passed test count.", "required": False},
        {"name": "failed", "type": "integer", "description": "Failed test count.", "required": False},
        {"name": "errors", "type": "integer", "description": "Error count.", "required": False},
        {"name": "skipped", "type": "integer", "description": "Skipped test count.", "required": False},
        {"name": "ok", "type": "boolean", "description": "True when failed=0 and errors=0.", "required": True},
        {"name": "failures", "type": "list", "description": "Capped [{name, reason, snippet}] failing-test rows.", "required": False},
        {"name": "summary", "type": "string", "description": "Compact one-line pass/fail summary.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether failures or text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error when no input, unreadable path or no result lines found.", "required": False},
    ],
    "config_schema": [
        {"name": "fs_allow_roots", "type": "string", "label": "Allowed Roots", "description": "Roots a log file path must stay inside (workspace + temp by default).", "required": False, "default": ""},
        {"name": "max_failures", "type": "integer", "label": "Max Failures", "description": "Maximum failing-test rows retained (1-30).", "required": False, "default": 12},
        {"name": "max_file_bytes", "type": "integer", "label": "Max File Bytes", "description": "Cap on the log file bytes read (max 512000).", "required": False, "default": 200000},
    ],
}
```

## Handler plan (`handler.py`)
- Class `TestReportHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`,
  `path_guard`). No cross-app imports, no core edits, no shell/execution.
- **Input source (two paths):**
  1. Explicit `text` param wins — pure, offline, human-drivable path.
  2. Else resolve `path` with
     `path_guard.resolve_fs_path(..., app_config=_app_config, expect="file",
     must_exist=True)`; read at most `max_file_bytes`, decode with replacement,
     reject NUL/binary content. Denied/outside paths use
     `path_guard.path_error_result`. If neither source → `success=False, error`
     with a hint to pass `text` or `path`.
- **Parsing (stdlib `re` only, no code execution):**
  - pytest lines: `FAILED <name> - <reason>`, `ERROR <name>`, `PASSED <name>`,
    and a trailing summary `N passed`, `N failed`, `N error(s)`, `N skipped`.
  - unittest / go lines: `FAIL: <name>`, `--- FAIL: <name>`, `ok  <name>`,
    `--- PASS`, and `Ran N tests` / `FAILED (failures=N)` summaries.
  - generic `PASS`/`FAIL`/`OK` result lines as a fallback.
  - **Counts:** prefer explicit summary numbers when present; otherwise count
    matched result lines. Clamp to sensible caps.
  - **Failures:** for each failing/error line capture `{name, reason, snippet}`
    where `snippet` is the following short indented block truncated to
    `max_snippet_chars`. Cap at `max_failures` and set `truncated`.
  - If no recognizable result lines are found → `success=False, error` ("no
    test result lines found"), so garbage input never looks green.
- **Result:** `success`, counts, `ok` (`failed==0 and errors==0`), `failures`,
  `summary` (`passed=N failed=N errors=N skipped=N ok=<bool>`), `truncated`,
  and `past_action_summary`. Execution is read into `_update_tabs` self-tab
  rewrite when `_tab_label` is present (standard pattern).
- **generate_interface:** `interface.build_interface` — header `[test_report]
  (label)`, the `summary` line, numbered `name - reason (snippet)` rows via
  `output.truncate_lines` (cap ~30 lines). Empty hint:
  `execute with {"text": "<test output>"}` or `{"path": "pytest.log"}`.
- **get_action_summary:** `test_report: <summary>`.
- **Safety:** read-only, no execution, path-guarded file reads, bounded
  bytes/failures/snippets, no network/secrets. No new shared helper needed
  (reuses `interface`/`output`/`path_guard`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `test_report`.
2. `{"open_app": "test_report", "params": {}}` → READ header + "Not executed
   yet" hint.
3. `{"command": "execute", "app_id": "test_report", "action": {"text": "..."
   containing \"FAILED tests/test_x.py::test_a - AssertionError: 1 != 2\" and a
   \"2 passed, 1 failed in 0.3s\" summary"}}` → READ `failed=1`, `passed=2`,
   `ok=false`, a `failures` row with name/reason/short snippet, and the summary
   line in the tab.
4. Execute with an all-green log (`"3 passed in 0.1s"`) → READ `passed=3`,
   `failed=0`, `ok=true`.
5. Execute with `{"path": "<saved log in workspace>"}` → READ the same parsed
   summary; execute with `{"path": "/etc/passwd"}` → READ clean path-guard
   `success=False` error.
6. Execute with `max_failures=1` on a multi-failure log → READ `truncated=true`
   and one failure row; execute with neither `text` nor `path` and with random
   text → READ clean `success=False` errors.
7. `{"list_tabs": true}` → confirm `_update_tabs` kept a single report tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **dev**
Rationale: it is the verification step of the coding loop beside `terminal`,
`python_sandbox` and `text_diff`, is stdlib-only (`re` + `path_guard` +
`interface`/`output`), and needs no new shared helper. Queue rank: **first in
the dev queue** — dev is fully built/idle; a structured pass/fail signal with a
failing-test list is the missing gate that stops edits being committed on
misread raw test output, and it hands naturally to `git`.
