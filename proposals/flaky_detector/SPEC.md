# Proposal: `flaky_detector` (dev)

Status: accepted by gate (2026-11-18) — built by dept/dev (commit 8905947, dev-check #6647 PASS) and merged to main by gate (2026-11-18); live in `apps/flaky_detector/`, checked off in `BATCH-QUEUE.md` and listed in README. See `proposals/README.md`.

## Purpose (the weakness)
The coding loop now gates a single change from every angle: `code_grep`/
`code_outline` locate, `traceback_explain`/`bug_repro` diagnose,
`change_impact`/`call_site_audit`/`edit_plan`/`patch_sketch` plan,
`patch_apply` edits, `test_scaffold`/`assertion_audit`/`error_path_audit`/
`test_coverage_map` author and audit tests, `test_selector` picks tests,
`python_sandbox` runs them and `test_report` reads one run's log. Every one of
those tools judges **one run or one diff**. None joins results *across* runs:

1. **A flaky test is indistinguishable from a real regression.** When
   `test_a` fails in run 2, passes in run 3 and fails again in run 4, the agent
   chases it with `bug_repro`/`traceback_explain` each time, or re-runs the
   whole suite via `test_selector` → `test_report`, burning budget on noise.
   The same interpretation is re-derived from raw logs on every turn
   (VISION.md lens #3).
2. **A lucky green is trusted.** When a deterministic failure happens to be
   masked in the latest run, `test_report.ok=true` flows straight into
   `commit_message`/`git`; nothing says "this green is untrustworthy — N tests
   flip".
3. **New vs. long-standing failures are conflated.** A test that just started
   failing in the latest run (a real regression from the current diff) gets the
   same treatment as one that has failed for ten runs, so `change_impact`/
   `git diff` triage is never prioritised.

`flaky_detector` is a deterministic, read-only, offline **cross-run test
stability classifier**: from a capped list of `test_report`-shaped run results
(optionally carrying an explicit per-test `observations` list), build each
test's status history, classify it as `flaky` / `deterministic_fail` /
`new_fail` / `intermittent_error` / `stable_pass`, emit capped rows and counts,
a `trustworthy_run` flag, and ready-to-paste next actions — a re-run hint and
`test_selector` params for flaky tests, `bug_repro` params for deterministic
failures, and a `git diff`/`change_impact` hint for new failures. It never
executes a test, touches a file or writes another tab. Distinct from
`test_report` (one run), `test_coverage_map` (static references),
`assertion_audit` (test quality), `failure_recovery` (compose-run retry policy)
and `run_log` (compose step trace).

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "flaky_detector",
    "name": "Flaky Detector",
    "description": (
        "Read-only offline cross-run test-stability classifier for the coding "
        "loop: from capped test_report-shaped runs (+ optional per-test "
        "observations) classify each test as flaky, deterministic_fail, "
        "new_fail, intermittent_error or stable_pass; emit counts, a "
        "trustworthy_run flag and ready-to-paste test_selector / bug_repro / "
        "change-verify next actions. No execution, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📉",
    "parameters": [
        {"name": "op", "type": "string", "description": "analyze|clear (default analyze).", "required": False, "default": "analyze", "enum": ["analyze", "clear"]},
        {"name": "runs", "type": "list", "description": "List (or JSON string) of test_report-shaped runs: [{label?, passed?, failed?, errors?, skipped?, ok?, failures?:[{name,reason?,snippet?}], observations?:[{name,status:pass|fail|error}]}].", "required": False},
        {"name": "min_flips", "type": "integer", "description": "Minimum pass<->fail status flips to call a test flaky (1-8).", "required": False, "default": 1},
        {"name": "rerun_count", "type": "integer", "description": "Repeats suggested in the flaky re-run hint (1-20).", "required": False, "default": 3},
        {"name": "max_runs", "type": "integer", "description": "Max runs consumed (1-30).", "required": False, "default": 12},
        {"name": "max_tests", "type": "integer", "description": "Max distinct tests tracked (1-60).", "required": False, "default": 30},
        {"name": "max_rows", "type": "integer", "description": "Max result rows (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per name/reason/snippet char cap (1-500).", "required": False, "default": 240},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a run list was parsed and a stability report emitted.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "run_count", "type": "integer", "description": "Runs consumed.", "required": False},
        {"name": "test_count", "type": "integer", "description": "Distinct tests tracked.", "required": False},
        {"name": "partial", "type": "boolean", "description": "True when a run omitted observations (failures-only fallback); classification is coarser.", "required": False},
        {"name": "tests", "type": "list", "description": "Capped [{name,status,appearances,pass_count,fail_count,error_count,flips,reason}] rows.", "required": False},
        {"name": "counts", "type": "object", "description": "{flaky,deterministic_fail,new_fail,intermittent_error,stable_pass,single_run}.", "required": False},
        {"name": "flaky", "type": "list", "description": "Capped names of flaky tests.", "required": False},
        {"name": "deterministic_fail", "type": "list", "description": "Capped names of tests failing every run they appear in.", "required": False},
        {"name": "new_fail", "type": "list", "description": "Capped names first seen failing in the latest run.", "required": False},
        {"name": "stable_pass", "type": "list", "description": "Capped names passing every run they appear in.", "required": False},
        {"name": "trustworthy_run", "type": "boolean", "description": "True when the latest run is clean and no flaky/deterministic failure exists.", "required": True},
        {"name": "rerun_hint", "type": "string", "description": "Capped 're-run <names> N times before trusting' hint for flaky tests.", "required": False},
        {"name": "select_params", "type": "string", "description": "Capped ready-to-paste test_selector.map params for flaky/new-fail test paths that look like files.", "required": False},
        {"name": "diagnose_params", "type": "string", "description": "Capped ready-to-paste bug_repro.build params from the top deterministic failure's reason/snippet.", "required": False},
        {"name": "change_hint", "type": "string", "description": "Capped 'new failure — check the current diff / change_impact' hint.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when runs/tests/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed runs, bad op or bad caps.", "required": False},
    ],
    "config_schema": [
        {"name": "min_flips", "type": "integer", "label": "Min Flips", "description": "Flips required to call flaky (1-8).", "required": False, "default": 1},
        {"name": "rerun_count", "type": "integer", "label": "Rerun Count", "description": "Suggested re-run repeats (1-20).", "required": False, "default": 3},
        {"name": "max_tests", "type": "integer", "label": "Max Tests", "description": "Max distinct tests tracked (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per name/reason/snippet cap (1-500).", "required": False, "default": 240},
    ],
}
```

## Handler plan (`handler.py`)
- Class `FlakyDetectorHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`/`collections`. No cross-app imports, no core edits, no
  file/shell/network I/O, no test execution.
- **State:** last report echoed into this app's own tab via `_update_tabs`
  (tab-authoritative — no new `#115` global); `op=clear` resets. Harness keys
  trusted (#107); caps via `ctx.get_app_config` with in-action fallback.
- **Input:** decode `runs` from a JSON string or native list; cap to `max_runs`;
  clamp `min_flips`/`rerun_count`/caps. Each run may carry `label` (default
  `r<n>`), numeric totals and `failures:[{name,reason,snippet}]`; an optional
  `observations:[{name,status}]` gives explicit per-test status for ALL tests in
  that run. Char-cap every name/reason/snippet. Empty/malformed runs, bad op or
  bad caps → clean `success=False`, state unchanged. If any run omits
  `observations`, set `partial=true` and derive status from `failures` only
  (a name absent from `failures` is "unknown", never counted as a pass).
- **History:** key tests by capped `name`. For each run, record a status per
  test: from `observations` when present (`pass`/`fail`/`error`), else
  `fail`/`error` from each `failure` (reason containing `timeout`/`race`/`Error`
  classes can be `error`, otherwise `fail`). Count `appearances`,
  `pass_count`, `fail_count`, `error_count`, and `flips` = adjacent transitions
  between `pass` and a failing status across the run sequence (run order)
  capped at `min_flips`+ for the flaky test.
- **Classification (priority order):**
  - `flaky` — `flips >= min_flips` (status crossed pass↔fail at least
    `min_flips` times).
  - `deterministic_fail` — appears in ≥2 runs, zero passes, at least one fail.
  - `intermittent_error` — appears in ≥2 runs with no pass, oscillating between
    `fail` and `error`.
  - `new_fail` — first ever appearance is a failing status in the **latest**
    run (not seen failing earlier).
  - `stable_pass` — appears in ≥2 runs, all `pass`.
  - `single_run` — seen exactly once and not new_fail.
  Emit a capped `reason` per row (e.g. "pass→fail→pass, 2 flips").
- **Counts & flags:** `counts` = capped bucket sizes; `trustworthy_run` = latest
  run has `ok=true` or all its observed statuses pass, AND no `flaky`, no
  `deterministic_fail` and no `new_fail` anywhere (a green with a known flaky
  or deterministic failure is never trusted). `success=True` even when the
  report is dirty.
- **Ready-to-paste next actions:**
  - `rerun_hint`: "Re-run <flaky names> <rerun_count>× before trusting the
    green." (omitted when no flaky tests).
  - `select_params`: `{"op":"map","paths":[...]}`, where a path is taken from a
    flaky/new-fail name that looks like `tests/test_x.py::test_y` or
    `test_x.py` (file portion only); empty `paths` with a hint when none look
    like files.
  - `diagnose_params`: `{"op":"build","message":<reason>,"source":<snippet>}`
    built from the top deterministic-fail failure (the exact shape
    `bug_repro.build` accepts), so diagnosis chains instead of overlapping.
  - `change_hint`: "New failure in the latest run — inspect the current diff
    (`git diff`) / `change_impact` before diagnosing." (omitted when no
    new_fail).
- **generate_interface:** `interface.build_interface` — header
  `[flaky_detector] (label)`, `Runs: <n>  Tests: <n>  Trustworthy: <bool>`,
  `flaky=<n> deterministic=<n> new=<n> stable=<n>`, capped `name — status
  (reason)` rows and capped hint lines via `output.truncate_lines` (~50 lines).
  Empty hint: `execute with {"op":"analyze","runs":[{...}, {...}]}`.
- **get_action_summary:** `flaky_detector: <op> -> runs=<n> tests=<n> flaky=<n> trustworthy=<bool>`.
- **Safety:** deterministic, read-only, offline stdlib; no files/shell/network,
  no test execution, no secrets; bounded runs/tests/rows/chars; never mutates
  another tab. No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `flaky_detector`,
   `test_selector`, `bug_repro`.
2. `{"open_app":"flaky_detector","params":{}}` → READ header + "analyze" hint.
3. Three runs with explicit `observations`: run1 `test_a=pass,test_b=fail,
   test_c=pass,test_d=pass`; run2 `test_a=fail,test_b=fail,test_c=pass,
   test_d=pass`; run3 `test_a=pass,test_b=fail,test_c=fail,test_d=pass` → READ
   `flaky=[test_a]`, `deterministic_fail=[test_b]`, `new_fail=[test_c]`,
   `stable_pass=[test_d]`, `Trustworthy: no`, flips=2 for test_a.
4. READ `rerun_hint` naming test_a with the repeat count, `diagnose_params`
   built from test_b's reason/snippet, and `change_hint` for test_c.
5. Paste `diagnose_params` into `bug_repro` (`build`) → READ a reproduction
   sketch keyed to test_b's failure; paste `select_params` into
   `test_selector` (`map`) → READ candidate test paths for the flaky/new tests.
6. A run list whose latest run is clean and where no test ever flips → READ
   `Trustworthy: yes`, empty flaky/deterministic/new lists, `stable_pass` filled.
7. Failures-only path (runs with `failures` but no `observations`) → READ
   `partial=true` and coarser rows (no false "pass" counts).
8. `min_flips=2` on a single-flip test → READ it drop out of `flaky`;
   `rerun_count` and caps (`max_tests`, `max_chars`) honored with `truncated=true`.
9. Error paths: empty `runs`, malformed runs JSON, `{"op":"nope"}` → each READ
   a clean `success=False`; `{"op":"clear"}` → READ empty.
10. `{"list_tabs":true}` → confirm a single detector tab; `{"close_tab":"<id>"}` → close it.

## Owning dept: **dev**
Rationale: it is a pure analysis layer for the coding loop, stdlib-only,
tab-state, no execution, no I/O, no new shared helper. Queue rank: **first in
the dev queue** — dev is fully built/idle (last builds `patch_sketch` and
`assertion_audit`) and every existing dev app judges one run or one diff, so a
flipping test is chased as a real regression and a masked failure is committed
on a lucky green; this joins results across runs and hands the diagnosis/verify
steps back to existing apps. It does not overlap `test_report` (one run's
counts), `test_coverage_map` (static references), `assertion_audit` (test
quality), `failure_recovery` (compose-run retry policy) or `run_log` (compose
step trace).
