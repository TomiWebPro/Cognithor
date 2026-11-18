# Proposal: `test_coverage_map` (dev)

Status: accepted by gate (2026-11-18) — built by dept/dev (commit 43e416a) and merged to main by gate (2026-11-18); live in `apps/test_coverage_map/`, queued in `queues/dev.md` and `BATCH-QUEUE.md`. See `proposals/README.md`.

## Purpose (the weakness)
The coding loop can author tests (`test_scaffold`), select them (`test_selector`),
read their output (`test_report`), diagnose a failure (`traceback_explain`) and
gate the change (`diff_review`/`scope_guard`/`call_site_audit`/`api_diff`) — but
nothing tells the agent **which source symbols are actually exercised by any
test**:

1. **Coverage is guessed, never measured.** When an agent adds or changes a
   public function it scaffolds one happy-path test and assumes the job is
   done. Untested public functions and untested branches ship silently; the
   gate apps only see the diff, not the coverage behind it.
2. **The agent cannot see what is already covered before authoring.**
   `code_outline` emits an AST symbol map and `code_grep` finds test references,
   but nothing joins the two into a `symbol → tests` view. With context rebuilt
   every turn, the agent re-derives this mapping by hand each time (VISION.md
   lens #3).
3. **No human-inspectable coverage picture in the simulator.** A human stepping
   through the loop sees "test passed" but not which public symbols have zero
   references, so they cannot steer the agent toward the real gaps.

`test_coverage_map` is a read-only, deterministic **test-coverage mapper**: parse
path-guarded source files and test files with `ast` (no execution), collect the
public symbols each source file defines and the symbol names each test file
references, join them into a capped `symbol → {covered, referenced_by}` map, and
emit `coverage_pct`, `untested` rows, `orphan_tests`, and a ready-to-paste
`test_scaffold` params sketch for the highest-value untested symbols. Stdlib
only, tab-state, fully human-observable in the simulator. Distinct from
`code_outline` (structure only), `call_site_audit` (callers of one signature),
`test_scaffold` (authors a skeleton) and `test_report` (parses results). No
I/O beyond guarded reads, no new shared helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "test_coverage_map",
    "name": "Test Coverage Map",
    "description": (
        "Read-only AST test-coverage mapper for the coding loop: join public "
        "source symbols to symbol references in test files, emit coverage_pct, "
        "untested symbols, orphan tests and a ready-to-paste test_scaffold "
        "params sketch. Offline, stdlib, no execution, no writes."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📊",
    "parameters": [
        {"name": "source_paths", "type": "string", "description": "Comma-separated path/glob list of source .py files under the working root (default '*.py').", "required": False, "default": "*.py"},
        {"name": "test_paths", "type": "string", "description": "Comma-separated path/glob list of test .py files (default 'test_*.py,tests/**/*.py').", "required": False, "default": "test_*.py,tests/**/*.py"},
        {"name": "include_private", "type": "boolean", "description": "Include _-prefixed symbols (default false).", "required": False, "default": False},
        {"name": "min_import_refs", "type": "integer", "description": "Count an import-only name reference as coverage (0=no, 1=yes, default 1).", "required": False, "default": 1},
        {"name": "max_files", "type": "integer", "description": "Max files parsed (1-200).", "required": False, "default": 60},
        {"name": "max_symbols", "type": "integer", "description": "Max source symbols retained (1-200).", "required": False, "default": 40},
        {"name": "max_rows", "type": "integer", "description": "Max rows per list output (1-100).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per sketch/reason char cap (1-1000).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when source+test files were parsed (an all-untested result is valid).", "required": True},
        {"name": "source_files", "type": "integer", "description": "Source files parsed.", "required": False},
        {"name": "test_files", "type": "integer", "description": "Test files parsed.", "required": False},
        {"name": "symbol_count", "type": "integer", "description": "Public symbols collected.", "required": False},
        {"name": "covered_count", "type": "integer", "description": "Symbols referenced by at least one test.", "required": False},
        {"name": "untested_count", "type": "integer", "description": "Symbols with no test reference.", "required": False},
        {"name": "coverage_pct", "type": "integer", "description": "Rounded 0-100 covered/symbol ratio.", "required": False},
        {"name": "untested", "type": "list", "description": "Capped [{symbol, qualname, file, line, signature, reason}] rows, symbol file order.", "required": False},
        {"name": "covered", "type": "list", "description": "Capped [{symbol, file, line, referenced_by}] rows.", "required": False},
        {"name": "orphan_tests", "type": "list", "description": "Capped [{file, test, reason}] rows for tests referencing no known symbol.", "required": False},
        {"name": "issues", "type": "list", "description": "Capped [{file, reason}] rows (syntax errors, skipped binaries, no tests found).", "required": False},
        {"name": "scaffold_params", "type": "dict", "description": "Ready-to-paste test_scaffold params {code_json, framework, case_kinds} for top untested symbols.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/symbols/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on no source files, bad globs or path-guard denial.", "required": False},
    ],
    "config_schema": [
        {"name": "max_files", "type": "integer", "label": "Max Files", "description": "Maximum files parsed (1-200).", "required": False, "default": 60},
        {"name": "max_symbols", "type": "integer", "label": "Max Symbols", "description": "Maximum symbols retained (1-200).", "required": False, "default": 40},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum rows per list output (1-100).", "required": False, "default": 20},
        {"name": "include_private", "type": "boolean", "label": "Include Private", "description": "Include _-prefixed symbols.", "required": False, "default": False},
    ],
}
```

## Handler plan (`handler.py`)
- Class `TestCoverageMapHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`path_guard`, `interface`,
  `output`). No cross-app imports, no core edits, no shell/network/writes.
- **Stateless:** a pure function of the guarded files, like `plan_validate`; the
  result is echoed into this app's own tab via `_update_tabs` so a human can
  read the map in context. No module-global ledger (no new #115 instance).
  Harness keys trusted/injected (#107); caps via `ctx.get_app_config` with an
  in-action fallback.
- **Input:** split `source_paths`/`test_paths` on commas, trim, resolve each with
  `apps._lib.path_guard.resolve_fs_path` against the agent working root; a path
  resolving outside allowed roots is a clean `success=False` error (never a
  silent skip). Glob expansion is bounded and capped at `max_files`;
  NUL/binary/oversized files are skipped into `issues`. `ast.parse` each file;
  a `SyntaxError` is recorded in `issues` and parsing continues.
- **Symbols:** from source AST, collect top-level `FunctionDef`/
  `AsyncFunctionDef`/`ClassDef` and public methods of top-level classes;
  `qualname = Class.method`, `signature` = cap-limited arg-name rendering from
  `args`/`kwonlyargs` (no annotations import needed). Skip `_`-prefixed names
  unless `include_private`. Cap at `max_symbols` and set `truncated`.
- **Test references:** from each test AST, collect all `ast.Name` ids and dotted
  `ast.Attribute` chains appearing inside function bodies (and import aliases
  when `min_import_refs=1`). Build `refs[name] -> capped [(file, test_func)]`.
  A test function whose body references none of the collected public symbols is
  an `orphan_tests` row (cap `max_rows`).
- **Join:** a symbol is `covered` when its `name` (or `qualname`) is in `refs`;
  `referenced_by` = capped test locations. Otherwise it is an `untested` row
  with `reason` (`no_test_reference`). `coverage_pct = round(100 *
  covered_count / symbol_count)` (0 when no symbols). `issues` also gets a
  `no_tests_found` row when `test_files == 0` (coverage then 0).
- **Hand-off:** `scaffold_params = {"code_json": <capped JSON list of
  {symbol, signature} for the first min(3, max_rows) untested symbols>,
  "framework": "pytest", "case_kinds": "happy,none_empty,boundary,raises"}` —
  ready to paste into `test_scaffold` so the map feeds the authoring step.
- **generate_interface:** `interface.build_interface` — header
  `[test_coverage_map] (label)`, `Symbols: <n>  Covered: <c>  Untested: <u>
  Coverage: <pct>%  Tests: <t>`, capped `untested: <qualname> (<file>:<line>)`
  rows, capped `orphan: <file> <test>` rows, and a
  `Scaffold: <scaffold_params>` hint via `output.truncate_lines` (~50 lines).
  Empty hint: `execute with {"source_paths":"*.py","test_paths":"test_*.py,tests/**/*.py"}`.
- **get_action_summary:** `test_coverage_map: coverage=<pct>% untested=<u> tests=<t>`.
- **Safety:** AST-only, stdlib, path-guarded, read-only; no execution, no shell,
  no writes, no network, no secrets. Bounded files/symbols/rows/chars; never
  mutates a tab other than its own. No new shared helper (reuses
  `path_guard`/`interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `test_coverage_map`.
2. `{"open_app": "test_coverage_map", "params": {}}` → READ header + "Not
   executed yet" hint.
3. A source file with 4 public functions and a test file calling 2 of them →
   `execute` → READ `symbol_count=4`, `covered_count=2`, `coverage_pct=50`, two
   `untested` rows and two `covered` rows with `referenced_by`.
4. Paste `scaffold_params` into `test_scaffold` → READ a skeleton for the
   untested symbols (hand-off check).
5. Add a test that only imports a symbol by name → READ that symbol move from
   `untested` to `covered` (with `min_import_refs=1`); set it to 0 → READ it
   stay untested.
6. Include a `_private` helper → absent by default; `{"include_private":true}` →
   READ it appear as a symbol.
7. A test function referencing none of the source symbols → READ an
   `orphan_tests` row.
8. `{"source_paths":"/etc/passwd"}` → READ a clean `success=False` path-guard
   error; a file with a `SyntaxError` → READ an `issues` row while other files
   still parse.
9. `{"max_files":1}` / `{"max_symbols":2}` / `{"max_rows":1}` on a larger tree →
   READ `truncated=True` and capped rows.
10. No test files present → READ `coverage_pct=0` and a `no_tests_found` issue.
11. `{"list_tabs":true}` → confirm `_update_tabs` kept a single coverage tab;
    `{"close_tab":"<id>"}` → close loop.

## Owning dept: **dev**
Rationale: it is the missing coverage-measurement gate of the coding loop,
beside `code_outline` (AST structure), `call_site_audit` (callers of one
signature), `test_scaffold` (authors skeletons) and `test_report` (parses test
output) — stdlib AST, path-guarded, tab-state, no new shared helper.
Queue rank: **first in the dev queue**. Dev is fully built/idle (last build
`api_diff`, 2026-11-18); every other dev app either locates code, authors a
test, runs it or gates the diff, so a public symbol with zero test references
still passes the whole loop. Distinct from `code_outline` (no test join),
`call_site_audit` (one target signature, not whole-tree coverage) and
`test_scaffold` (generates tests rather than measuring their reach).
