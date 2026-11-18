# Proposal: `error_path_audit` (dev)

Status: accepted by gate (2026-11-18) — built and merged to main (2026-11-18, gate: error_path_audit/⚠️). See `proposals/README.md`.

## Purpose (the weakness)
The coding loop can locate, author, select, run and review tests, but it cannot
say **which error-handling branches are actually tested**:

1. **`test_coverage_map` measures symbol references, not branches.** It joins
   public symbols to names mentioned in tests, so a function whose happy path
   is called once is reported "covered" even when its `raise`, `except` and
   `finally` blocks have never been exercised. The most failure-prone code —
   the error path — is invisible to the coverage number agents report.
2. **`test_scaffold` authors cases but nothing audits them.** The scaffold can
   emit `raises` cases with `TODO: expected` placeholders, and
   `test_selector`/`test_report` only run and report what exists. If the agent
   keeps the happy-path cases and drops the `raises` ones, no gate notices.
3. **`traceback_explain` is post-hoc.** It explains a failure after it happens;
   `secret_scan`, `lint_report`, `diff_review` and `scope_guard` look at safety,
   style, diff meaning and scope — none asks "is this error path covered before
   we ship?" Agents therefore commit error handling that fails the first time
   it is exercised in production.

`error_path_audit` is a deterministic, read-only **error-path coverage
auditor** for the coding loop: parse path-guarded working-dir source and test
files with `ast` (never import or execute them), collect each function's error
constructs (`raise`, `except` handlers with their exception types, `finally`),
collect exception-exercising patterns in tests (`pytest.raises`,
`assertRaises`, `assertRaisesRegex`), match tests to source symbols by name (the
`test_coverage_map` join), and emit capped `{file, symbol, line, error_kinds,
covered, evidence}` rows, `untested_error_paths`, counts, and a ready-to-paste
`test_scaffold` params sketch (`case_kinds:["raises"]`) for the top uncovered
symbols. Standard-library `ast`, guarded reads only, no writes/network/execution.

Distinct from `test_coverage_map` (public-symbol references, no branch
analysis), `test_scaffold` (writes skeletons, does not audit coverage),
`test_selector`/`test_report` (run/report tests), and `traceback_explain`
(post-hoc failure explanation).

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "error_path_audit",
    "name": "Error Path Audit",
    "description": (
        "Read-only AST error-path coverage auditor for the coding loop: parse "
        "path-guarded source+test .py files (no execution), join each function's "
        "raise/except/finally branches to exception-exercising tests, emit capped "
        "rows, untested_error_paths, counts and a ready-to-paste test_scaffold "
        "raises-case sketch. Guarded reads only; no writes, no network."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "⚠️",
    "parameters": [
        {"name": "op", "type": "string", "description": "audit|clear (default audit).", "required": False, "default": "audit", "enum": ["audit", "clear"]},
        {"name": "source_paths", "type": "string", "description": "Comma-separated path/glob list of source .py files under the working root (default '*.py').", "required": False, "default": "*.py"},
        {"name": "test_paths", "type": "string", "description": "Comma-separated path/glob list of test .py files (default 'test_*.py,tests/**/*.py').", "required": False, "default": "test_*.py,tests/**/*.py"},
        {"name": "framework", "type": "string", "description": "pytest|unittest|auto (default auto = detect from test text).", "required": False, "default": "auto", "enum": ["pytest", "unittest", "auto"]},
        {"name": "include_private", "type": "boolean", "description": "Include _-prefixed symbols (default false).", "required": False, "default": False},
        {"name": "max_files", "type": "integer", "description": "Max files parsed (1-200).", "required": False, "default": 60},
        {"name": "max_symbols", "type": "integer", "description": "Max source functions retained (1-200).", "required": False, "default": 40},
        {"name": "max_rows", "type": "integer", "description": "Max rows per list output (1-100).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per reason/sketch char cap (1-1000).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when source+test files were parsed (an all-untested result is valid).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "source_files", "type": "integer", "description": "Source files parsed.", "required": False},
        {"name": "test_files", "type": "integer", "description": "Test files parsed.", "required": False},
        {"name": "symbol_count", "type": "integer", "description": "Functions with at least one error construct.", "required": False},
        {"name": "error_path_count", "type": "integer", "description": "Total raise/except/finally constructs found.", "required": False},
        {"name": "covered_count", "type": "integer", "description": "Functions whose error paths have an exception-exercising test.", "required": False},
        {"name": "untested_count", "type": "integer", "description": "Functions with error paths and no exception-exercising test.", "required": False},
        {"name": "coverage_pct", "type": "integer", "description": "Rounded 0-100 covered/symbol ratio.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{file, symbol, line, error_kinds, covered, evidence}] rows.", "required": False},
        {"name": "issues", "type": "list", "description": "Capped [{file, reason}] rows (syntax errors, skipped binaries, no tests found).", "required": False},
        {"name": "scaffold_params", "type": "dict", "description": "Ready-to-paste test_scaffold params {code_json, framework, case_kinds:['raises']} for top uncovered symbols.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/symbols/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on no source files, bad globs or path-guard denial.", "required": False},
    ],
    "config_schema": [
        {"name": "working_dir", "type": "string", "label": "Working Directory", "description": "Default path root; relative patterns resolve against it.", "required": False, "default": "."},
        {"name": "max_files", "type": "integer", "label": "Max Files", "description": "Maximum files parsed (1-200).", "required": False, "default": 60},
        {"name": "max_symbols", "type": "integer", "label": "Max Symbols", "description": "Maximum functions retained (1-200).", "required": False, "default": 40},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum rows per list output (1-100).", "required": False, "default": 20},
        {"name": "include_private", "type": "boolean", "label": "Include Private", "description": "Include _-prefixed symbols.", "required": False, "default": False},
    ],
}
```

## Handler plan (`handler.py`)
- Class `ErrorPathAuditHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`,
  `path_guard`). Reuses the already-shared `apps/_lib/path_guard.py` exactly as
  `test_coverage_map` does — **no new shared helper**, no cross-app imports, no
  core edits.
- **File discovery:** resolve `source_paths`/`test_paths` comma/glob lists via
  `resolve_fs_path` + `fnmatch` under the path guard, skip the standard
  generated dirs (`.git`, `__pycache__`, `.venv`, `build`, ...), cap file count
  and total bytes; a `/etc/...` or traversal path returns a clean
  `success=False` path-guard error. Read bytes are decoded with replacement and
  parsed with `ast.parse`; a syntax error adds an `issues` row and is skipped.
- **Source scan:** walk each `ast.Module` for `FunctionDef`/`AsyncFunctionDef`
  (and nested methods via qualname). For each function collect bounded error
  constructs by walking its body but *skipping nested function definitions*:
  `raise` (record whether it raises a named exception), `except` handlers
  (exception type names, or `bare_except`), and `finally`. A function with no
  such construct is not a row. Cap `error_path_count` per function and the
  number of functions at `max_symbols`.
- **Test scan:** walk test files for exception-exercising constructs —
  `with pytest.raises(...)`, `pytest.raises(...)` used as a context manager,
  `self.assertRaises`/`assertRaisesRegex` (with/without `with`), and record the
  enclosing test name plus the nearest called symbol name. Detect `framework`
  from imports (`pytest` vs `unittest`) when `auto`. A test that merely calls a
  symbol without a raise pattern is **not** exception coverage (that is the
  distinction from `test_coverage_map`).
- **Join:** for each source function with error constructs, `covered=true` when
  at least one test exception-pattern references its symbol name; `partial`
  when patterns exist but none name the symbol (ambiguous — surfaced as an
  `issues`-style evidence note in the row); `covered=false` otherwise. `evidence`
  carries up to `max_chars` of the matching test name/pattern. Counts and
  `coverage_pct` derive from rows; `untested_error_paths = untested_count`.
- **State / echo:** stateless computation; the result and the resolved patterns
  are echoed into this app's own tab via `_update_tabs` under the same
  `_tab_label` (the `test_coverage_map` pattern), so a human can read the verdict
  after the context rebuild. Harness keys trusted (#107); caps via
  `ctx.get_app_config` with in-action fallback. `op=clear` resets the tab.
- **generate_interface:** `interface.build_interface` — header
  `[error_path_audit] (label)`, `Symbols: N  Error paths: E  Covered: C  Untested: U  Coverage: P%`,
  capped `<symbol> [covered|partial|untested] <error_kinds> — <evidence> (file:line)`
  rows, a `Next: <scaffold_params>` hint and capped `issues` via
  `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"source_paths":"*.py","test_paths":"test_*.py,tests/**/*.py"}`.
- **get_action_summary:** `error_path_audit: untested=U/E symbols=N coverage=P%`.
- **Safety:** deterministic AST reads only; no imports, no execution, no writes,
  no shell, no network, no secrets; bounded files/symbols/paths/rows/chars;
  never mutates another tab.

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `error_path_audit`.
2. `{"open_app": "error_path_audit", "params": {}}` → READ header + "Not executed
   yet" hint.
3. Stage a source file with `def f(x): if x < 0: raise ValueError(...)` and a
   test file that only calls `f(1)`; `{"source_paths":"*.py","test_paths":"test_*.py"}`
   → READ `Symbols: 1`, `Error paths: >=1`, `Untested: 1`, `Coverage: 0%`, a row
   `f [untested] raise ...`, and a `scaffold_params` sketch with
   `case_kinds:['raises']`.
4. Add a `with pytest.raises(ValueError): f(-1)` test → re-audit → READ
   `Covered: 1`, `Untested: 0`, `Coverage: 100%`, `evidence` naming the raise
   test.
5. Add a `try/except OSError` + `finally` function with no raise test → READ a
   row whose `error_kinds` includes both `except` and `finally` and is
   `untested`.
6. A test using `self.assertRaises` under `framework":"unittest"` → READ that
   case scored as covered; switch `framework":"pytest"` → READ the unittest
   pattern ignored and the function untested (framework filter observed).
7. A syntax-error source file → READ an `issues` row and the other files still
   audited; `{"source_paths":"/etc/passwd"}` → READ a clean path-guard error;
   no test files → READ `Test files: 0` with all error paths untested.
8. `{"max_rows":1,"max_symbols":1}` on a multi-function fixture → READ
   `truncated=True` with one row; `{"op":"clear"}` → READ header reset.
9. Paste `scaffold_params` into `test_scaffold` → READ a bounded inert
   `raises` skeleton for the uncovered symbol (hand-off observed end to end).
10. `{"list_tabs":true}` → confirm a single audit tab; `{"close_tab":"<id>"}` →
    close loop.

## Owning dept: **dev**
Rationale: it is the missing branch-coverage gate of the coding loop, beside
`test_coverage_map` (symbol coverage) and `test_scaffold` (test authoring), and
it hands straight back to `test_scaffold` → `python_sandbox` → `test_report`.
Stdlib `ast` + the existing `apps/_lib/path_guard`, read-only, no new shared
helper. Queue rank: **first in the dev queue** — dev is effectively idle (its
only earlier pending app, `test_selector`, is still unbuilt) and every existing
dev test app measures, runs or reports tests; none checks that the error paths
agents explicitly wrote are exercised, so the riskiest code ships green. Low
cost, isolated, and it turns `test_coverage_map`'s number into an actionable
`raises`-case request.
