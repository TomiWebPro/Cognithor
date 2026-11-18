# Proposal: `assertion_audit` (dev)

Status: accepted by gate (2026-11-18) — built by dept/dev and merged to main by gate (2026-11-18, dev-check #6547 PASS); live in `apps/assertion_audit/`, checked off in `BATCH-QUEUE.md` and listed in README. See `proposals/README.md`.

## Purpose (the weakness)
The coding loop can author tests (`test_scaffold`), pick them (`test_selector`),
run them (`python_sandbox`), read the result (`test_report`), map symbol coverage
(`test_coverage_map`) and exercise error branches (`error_path_audit`) — but it
never checks **whether the tests actually assert anything**:

1. **Green tests that test nothing pass every gate.** A `def test_x(): pass`, a
   body that only calls the function, `assert True`, `assert x == x`, or
   `pytest.raises(Exception)` all show up as passing in `test_report` and as
   "covered" in `test_coverage_map`, so a symbol is reported tested while no
   behaviour is verified.
2. **Scaffold placeholders ship unfilled.** `test_scaffold` deliberately emits
   `TODO: expected` / `TODO: arrange` placeholders; nothing detects a skeleton
   that was written and committed without ever filling them in, so tests execute
   green but assert a placeholder.
3. **Broad exception assertions hide regressions.** `assertRaises(Exception)` /
   `pytest.raises(Exception)` pass for *any* exception, including the wrong one —
   `error_path_audit` checks that an error path has a test, not that the test
   names the right exception.
4. **The agent re-reads test files by hand every turn.** With no assertion signal
   it re-parses each test file to guess which cases are real (VISION.md lens #3).

`assertion_audit` is a deterministic, read-only **test-quality gate** for the
coding loop: parse bounded test source (inline `source`, a path-guarded `.py`
`path`, or a `tests_json` list) with `ast` — never execute it — and for each
`test_*` function classify its assertions into capped issue rows:
`no_assert` (no assert/assert* call), `placeholder` (`TODO: expected`/`TODO:
arrange` left in), `trivial` (`assert True`, self-comparison, truthy constant),
`broad_raises` (`pytest.raises(Exception)` / `assertRaises(Exception)`) or `ok`.
It emits per-test rows `{file, line, test, assertions, verdict, issues, reason}`,
counts, a `trustworthy` flag, a `read_params` focus hint for the first issue and
a ready-to-paste `test_scaffold` params sketch for placeholder tests. Stdlib
`ast`/`json`/`re` + `path_guard`, tab-state, fully human-observable in the
simulator.

Distinct from `test_report` (parses a finished log, not test source),
`test_coverage_map` (symbol references, not assertion quality),
`error_path_audit` (error-branch presence, not assertion strength),
`test_scaffold` (authors skeletons) and `test_selector` (chooses files to run).
No new shared helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "assertion_audit",
    "name": "Assertion Audit",
    "description": (
        "Read-only AST test-quality gate for the coding loop: parse bounded test "
        "source (inline, path-guarded file or a list) without executing it and "
        "flag test_* functions with no assertion, unfilled TODO placeholders, "
        "trivial asserts or broad Exception raises; emit capped rows, counts, a "
        "trustworthy flag, a focus hint and a ready-to-paste test_scaffold sketch."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔍",
    "parameters": [
        {"name": "op", "type": "string", "description": "audit|clear (default audit).", "required": False, "default": "audit", "enum": ["audit", "clear"]},
        {"name": "source", "type": "string", "description": "Inline test source text (used instead of path/tests_json).", "required": False},
        {"name": "path", "type": "string", "description": "Path-guarded working-dir .py test file to parse instead of inline source.", "required": False},
        {"name": "tests_json", "type": "list", "description": "List of {path?, source} test units to audit in one call. A JSON string is also accepted.", "required": False},
        {"name": "include_unittest", "type": "boolean", "description": "Also audit TestCase methods named test_* (default true).", "required": False, "default": True},
        {"name": "max_files", "type": "integer", "description": "Max test units consumed (1-60).", "required": False, "default": 20},
        {"name": "max_tests", "type": "integer", "description": "Max test functions inspected (1-200).", "required": False, "default": 80},
        {"name": "max_rows", "type": "integer", "description": "Max row outputs (1-50).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per snippet/reason/sketch char cap (1-500).", "required": False, "default": 240},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when source parsed and an audit ran (an untrustworthy result is a valid finding).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "tests_scanned", "type": "integer", "description": "test_* functions inspected.", "required": False},
        {"name": "ok_count", "type": "integer", "description": "Tests with at least one non-trivial assertion and no issue.", "required": False},
        {"name": "no_assert_count", "type": "integer", "description": "Tests with no assertion.", "required": False},
        {"name": "placeholder_count", "type": "integer", "description": "Tests with an unfilled TODO placeholder.", "required": False},
        {"name": "trivial_count", "type": "integer", "description": "Tests with a trivial/self-comparison assertion.", "required": False},
        {"name": "broad_raises_count", "type": "integer", "description": "Tests catching bare Exception.", "required": False},
        {"name": "trustworthy", "type": "boolean", "description": "True only when tests_scanned>0 and every test is ok.", "required": True},
        {"name": "rows", "type": "list", "description": "Capped [{file, line, test, assertions, verdict, issues, reason}] rows.", "required": False},
        {"name": "read_params", "type": "string", "description": "Ready-to-paste read_from_file params for the first issue's file:line, else empty.", "required": False},
        {"name": "scaffold_params", "type": "string", "description": "Ready-to-paste test_scaffold params for placeholder tests, else empty.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/tests/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on no input, malformed JSON, SyntaxError, bad path or invalid op.", "required": False},
    ],
    "config_schema": [
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum row outputs (1-50).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per snippet/reason char cap (1-500).", "required": False, "default": 240},
        {"name": "include_unittest", "type": "boolean", "label": "Include unittest", "description": "Audit TestCase test_* methods too.", "required": False, "default": True},
    ],
}
```

## Handler plan (`handler.py`)
- Class `AssertionAuditHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`,
  `path_guard` for the optional file read). No cross-app imports, no core edits,
  no execution, no writes, no network.
- **Input:** prefer inline `source`; else `path` via
  `apps/_lib/path_guard.resolve_fs_path` (denied/missing/oversized → clean
  `success=False`); else `tests_json` list of `{path?, source}` units, capped at
  `max_files`. Decode JSON strings; cap each unit's bytes/lines. No input or
  `op=clear` with no state → clean error/reset respectively.
- **AST analysis (parse only):** `ast.parse` each unit (SyntaxError → clean
  error). Walk `FunctionDef`/`AsyncFunctionDef` whose name starts with `test`
  (including `TestCase` methods when `include_unittest`), capped at `max_tests`.
  For each, collect assertion nodes in its subtree (skipping nested `test_*`
  defs): `ast.Assert`, calls to `self.assert*` / bare `assert*` attributes, and
  `pytest.raises` / `assertRaises` context managers. Record the bare assertion
  count and the 1-based `line`.
- **Classification (ordered, capped):** `placeholder` if the raw source window
  contains `TODO: expected` / `TODO: arrange` (the `test_scaffold` markers);
  `no_assert` if zero assertions or the body is only `pass`/calls/prints;
  `trivial` if any assertion is `assert True`, a truthy literal, or a
  self-comparison (`x == x`, `x != x`); `broad_raises` if a raises call names
  `Exception`/`BaseException` instead of a concrete type; else `ok`. A test can
  carry multiple issues; `verdict` is the highest-priority one. Every row records
  `{file, line, test, assertions, verdict, issues, reason}` (capped).
- **Output shaping:** counts per verdict; `trustworthy = tests_scanned>0 and all
  verdicts ok`; `read_params` points at the first non-ok row's file:line;
  `scaffold_params` is a capped `test_scaffold` sketch for a placeholder test.
  All strings/lists capped; `truncated` set when any cap bites. An untrustworthy
  audit is `success=True`.
- **State / echo:** last result echoed into this app's own tab via `_update_tabs`
  under the same `_tab_label` (the `bug_repro`/`edit_plan` pattern); harness keys
  trusted (#107); caps via `ctx.get_app_config` with in-action fallback.
- **generate_interface:** `interface.build_interface` — header
  `[assertion_audit] (label)`, `Tests: <n>  Trustworthy: <bool>  Placeholders: <n>`,
  capped `✓|✗ <test> — <verdict>: <reason>` rows and a capped `Next: <read/scaffold
  hint>` line via `output.truncate_lines` (~50 lines). Empty hint:
  `{"source":"def test_x():\n    assert True"}`.
- **get_action_summary:** `assertion_audit: trustworthy=<bool> tests=N issues=M`.
- **Safety:** deterministic, read-only, stdlib only; path-guarded reads only, no
  writes, no execution of parsed source, no network, no secrets; bounded
  files/tests/rows/chars; never mutates another tab. No new shared helper
  (reuses `interface`/`output`/`path_guard`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `assertion_audit`.
2. `{"open_app":"assertion_audit","params":{}}` → READ header + "Not executed yet" hint.
3. Feed inline `source` with `def test_ok(): assert add(1,2) == 3` → READ
   `Trustworthy: yes`, one `✓ ok` row, `assertions=1`, empty hints.
4. `def test_blank(): pass` plus `def test_call(): add(1,2)` → READ two `✗
   no_assert` rows, `Trustworthy: no`, a `read_params` focus hint.
5. `assert True`, `assert x == x`, `assert 1` → READ `trivial` rows with reasons
   naming the trivial expression.
6. A `test_scaffold`-shaped test with `assert result ==  # TODO: expected` →
   READ a `placeholder` row and a ready-to-paste `scaffold_params`.
7. `with pytest.raises(Exception): ...` vs `pytest.raises(ValueError)` → READ
   `broad_raises` for the first and `ok` for the concrete type (same for
   `assertRaises` when `include_unittest=true`).
8. `{"path":"tests/test_demo.py"}` → READ a path-guarded file parsed and audited;
   `{"path":"/etc/passwd"}` → READ a clean `success=False` path-guard denial.
9. `{"tests_json":[{...},{...}]}` → READ both units audited; `{"source":"def bad("}`
   → READ clean `success=False` SyntaxError; empty input, malformed JSON,
   `{"op":"nope"}` → READ clean errors; `{"max_rows":1}` → READ `truncated=true`;
   `{"op":"clear"}` → READ header reset.
10. `{"list_tabs":true}` → confirm a single audit tab; `{"close_tab":"<id>"}` →
    close loop.

## Owning dept: **dev**
Rationale: it is the missing *assertion-quality* gate of the coding loop, beside
`test_scaffold` (author) → `test_selector` (pick) → `python_sandbox` (run) →
`test_report` (pass/fail) → `test_coverage_map`/`error_path_audit` (breadth): all
of them report green on tests that assert nothing, so this cheap AST gate is the
only check that the tests are meaningful. Stdlib AST-only, path-guarded,
tab-state, no execution/writes/network, no new shared helper. Queue rank:
**first in the dev queue** — dev is fully built/idle (last build `bug_repro`) and
every existing dev test app measures presence/results, not assertion strength,
so placeholder and trivial tests pass the whole loop. Distinct from all existing
dev apps — none inspects test assertion quality.
