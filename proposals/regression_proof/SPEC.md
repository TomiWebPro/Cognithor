# Proposal: `regression_proof` (dev)

Status: accepted by gate (2026-11-18) — built by dept/dev (commits 4c0b37c + ebbca32; dev-check verifier run #6907 FAIL artifact, but its own observation showed 45 manifests OK / 0 real FAILs and the app's open→execute→READ-context proof passed) and merged to main by gate (2026-11-18, merges 56c25ec + e5aba86); live in `apps/regression_proof/`, checked off in `BATCH-QUEUE.md` and listed in README (105 apps). Gate's post-merge `tests/sim_observe.py` (exit 0, all 45 manifests OK, 105-app catalog incl. regression_proof; session start, catalog, open/execute/close, write->read roundtrip, terminal and garbage feedback all observed; 2 fail->pass proofs verified=True + change_scorecard/git hand-offs, #064 no-op DB writes=0) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)

The coding loop can locate code (`code_grep`, `code_outline`), diagnose a
failure (`traceback_explain`, `bug_repro`), sketch and apply a fix
(`patch_sketch`, `patch_apply`), author tests (`test_scaffold`), select and run
them (`test_selector` → `python_sandbox` → `test_report`), and aggregate gates
before commit (`change_scorecard`, `commit_message`). What it **cannot answer
is "did a test actually prove the fix?"** Concretely:

1. **Green is treated as proven.** An agent commits on "tests pass now" even
   when those tests were already green before the change — no test ever failed
   on the old code, so nothing demonstrates the fix did anything. The bug can
   silently return.
2. **The before→after transition is never classified.** `test_report` parses
   one run; `flaky_detector` classifies stability across runs but not fix
   causality; `change_scorecard` aggregates pass/fail flags but not the
   fail→pass flip; `bug_repro` produces a repro sketch but never checks that
   the repro was captured as a test. So a still-red test, a newly regressed
   test and a genuine regression proof all look like "a test result".
3. **No human-inspectable proof view.** A person stepping into the simulator
   sees a before log, an after log and a diff, but no compact line saying "2
   fail→pass, 1 already green, 1 still red, verified = no" — the
   human-drivability rule fails exactly at the commit decision.

`regression_proof` is a read-only, deterministic **change-verification gate**
for the coding loop: accept a capped *before* and *after* pair of
`test_report`-shaped results (`{name, status, reason?}`), match tests by name,
classify each transition (`regression_proven` fail→pass, `already_green`
pass→pass, `still_red`, `regressed` pass→fail, `new_pass`, `missing_after`,
`unknown`), and emit a `verified` flag, counts, capped rows, `proven`/`unproven`
lists and a ready-to-paste handoff. It **does not run tests or execute code** —
it classifies supplied results exactly as `test_report` inspects a log.
`op=record` stores a named before/after snapshot; `op=analyze` scores supplied
or recorded data; `list`/`clear` manage state. Stdlib `json`/`re`, tab-state,
no I/O, no new shared helper.

Distinct from `change_scorecard` (aggregates finished gate flags, no
before→after causality), `flaky_detector` (test stability, not fix proof),
`test_report` (one run), `test_scaffold` (authors skeletons), `test_selector`
(picks tests to run), `bug_repro` (builds a repro sketch) and `patch_sketch`
(emits a diff sketch).

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "regression_proof",
    "name": "Regression Proof",
    "description": (
        "Read-only coding-loop change-verification gate: from before/after "
        "test-report-shaped results, classify each test's fail->pass transition, "
        "emit a verified flag, proven/unproven lists, counts and a ready-to-paste "
        "change_scorecard/git or test_scaffold/bug_repro handoff. No execution, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔬",
    "parameters": [
        {"name": "op", "type": "string", "description": "record|analyze|list|clear (default analyze). record stores a named before/after pair; analyze scores supplied or recorded data.", "required": False, "default": "analyze", "enum": ["record", "analyze", "list", "clear"]},
        {"name": "name", "type": "string", "description": "Snapshot name for record/list; default 'default'.", "required": False, "default": "default"},
        {"name": "before_json", "type": "string", "description": "Before-fix test results: JSON list of {name,status,reason?} or {tests:[...]} / name->status object (test_report shape).", "required": False, "default": "[]"},
        {"name": "after_json", "type": "string", "description": "After-fix test results, same shape as before_json.", "required": False, "default": "[]"},
        {"name": "fix_json", "type": "string", "description": "Optional {diff?, files?, focus?} from patch_sketch/patch_apply, echoed in the verified handoff.", "required": False},
        {"name": "diagnosis_json", "type": "string", "description": "Optional bug_repro/traceback_explain result used only for the still-red handoff hint.", "required": False},
        {"name": "match_mode", "type": "string", "description": "exact|normalized test-name matching (normalized lowercases and strips class/path/param prefixes).", "required": False, "default": "normalized", "enum": ["exact", "normalized"]},
        {"name": "treat_error", "type": "boolean", "description": "Treat status 'error' as fail (default true).", "required": False, "default": True},
        {"name": "treat_skip", "type": "string", "description": "How to treat 'skip': fail|ignore (default ignore).", "required": False, "default": "ignore", "enum": ["fail", "ignore"]},
        {"name": "max_tests", "type": "integer", "description": "Max test results consumed per side (1-100, default 60).", "required": False, "default": 60},
        {"name": "max_rows", "type": "integer", "description": "Max transition rows emitted (1-60, default 30).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per name/reason/hint char cap (1-500, default 240).", "required": False, "default": 240},
        {"name": "state_json", "type": "string", "description": "Optional state seed/transplant for named snapshots (self-tab authoritative).", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op completed (verified=false is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Snapshot used/affected.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{name, before, after, verdict, reason}] transition rows.", "required": False},
        {"name": "counts", "type": "object", "description": "{regression_proven, already_green, still_red, regressed, new_pass, missing_after, unknown} counts.", "required": False},
        {"name": "proven", "type": "list", "description": "Test names that flipped fail->pass (the actual regression proofs).", "required": False},
        {"name": "unproven", "type": "list", "description": "Test names that were already green or were never captured failing.", "required": False},
        {"name": "regressions", "type": "list", "description": "Test names that flipped pass->fail.", "required": False},
        {"name": "verified", "type": "boolean", "description": "True iff >=1 regression_proven and no still_red or regressed.", "required": True},
        {"name": "trustworthy", "type": "boolean", "description": "Verified plus no unknown/missing_after rows.", "required": False},
        {"name": "next_action", "type": "string", "description": "Ready-to-paste change_scorecard/git sketch when verified; test_scaffold/bug_repro/re-test sketch otherwise.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when tests/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, empty results, bad op/caps/match_mode.", "required": False},
    ],
    "config_schema": [
        {"name": "match_mode", "type": "string", "label": "Match Mode", "description": "exact|normalized test-name matching.", "required": False, "default": "normalized"},
        {"name": "treat_error", "type": "boolean", "label": "Treat Error As Fail", "description": "Count 'error' status as fail.", "required": False, "default": True},
        {"name": "max_tests", "type": "integer", "label": "Max Tests", "description": "Max test results per side (1-100).", "required": False, "default": 60},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/hint char cap (1-500).", "required": False, "default": 240},
    ],
}
```

## Handler plan (`handler.py`)

- Class `RegressionProofHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`. No cross-app imports, no core edits, no file/shell/network
  I/O, no execution — it only *classifies supplied results* and *emits params*.
- **State:** named before/after snapshots live in this app's own tab via
  `_update_tabs` (tab-authoritative — no new module global, no #115 instance);
  `state_json` seeds/transplants; `op=clear` resets. Harness keys trusted
  (#107); caps via `ctx.get_app_config` (`_app_config_from`) with in-action
  fallback. `op=record` validates the two result sets, stores them, echoes
  state and returns the snapshot name.
- **Decode + normalize:** accept each side as a JSON string or native value —
  a list of `{name,status,reason?}`, a `{tests:[...]}` object, or a
  `name -> status` object. Normalize status to `pass`/`fail`/`error`/`skip`
  (unknown → `unknown`); `error` maps to `fail` when `treat_error`, `skip` maps
  to `fail`/`ignore` per `treat_skip`. Cap `max_tests`, drop nameless entries.
  Match names `exact` or `normalized` (lowercase; strip module/class/path and
  trailing `[param]` segments).
- **Transition table (deterministic):** matched by name —
  `fail|error -> pass` = `regression_proven`; `pass -> pass` = `already_green`;
  `fail|error -> fail|error` = `still_red`; `pass -> fail|error` = `regressed`;
  before-absent + after-pass = `new_pass`; before-present + after-absent =
  `missing_after`; anything else = `unknown`. Fixed `reason` per verdict.
  Never infer a pass that was not reported.
- **Verdict:** `verified = len(proven) >= 1 and counts.still_red == 0 and
  counts.regressed == 0`; `trustworthy = verified and missing_after == 0 and
  unknown == 0`. A fix supported only by `already_green`/`new_pass` is never
  verified — no fabricated proof.
- **Handoff:** verified → a `change_scorecard.results` sketch (before/after
  flags + fix_json files) and a `git` commit hint; otherwise → a
  `test_scaffold` sketch for `unproven`/`already_green` names, a `bug_repro`
  hint for `still_red` (carrying diagnosis_json when present) and an explicit
  re-test reminder. Empty input yields a clean `verified=false` with a
  `test_report`-capture hint — observe, don't assert.
- **generate_interface:** `interface.build_interface` — header
  `[regression_proof] (label)`, line
  `Tests: N  Proven: P  Unproven: U  Red: R  Regressed: X  Verified: <bool>`,
  capped `<name> <before>-><after> <verdict> — <reason>` rows and a `Next:` line
  via `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"before_json":"[{\"name\":\"t1\",\"status\":\"fail\"}]","after_json":"[{\"name\":\"t1\",\"status\":\"pass\"}]"}`.
- **get_action_summary:** `regression_proof: <op> -> proven=P red=R verified=<bool>`.
- **Safety:** deterministic, read-only, stdlib only; no files/shell/network,
  no test execution, no writes, no secrets; bounded tests/rows/chars; never
  mutates or runs another app. No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `regression_proof`,
   `test_report`, `test_scaffold`, `bug_repro`, `change_scorecard`, `git`.
2. `{"open_app":"regression_proof","params":{}}` → READ header + "before/after" hint.
3. `before_json=[t1 fail, t2 fail]`, `after_json=[t1 pass, t2 pass]` →
   `analyze` → READ `rows` with two `regression_proven`, `counts.proven=2`,
   `verified=true`, `trustworthy=true`, and the `change_scorecard`/`git`
   `next_action`.
4. Paste the `change_scorecard` hint → READ accepted results; paste the `git`
   hint → READ the commit sketch.
5. `before=[t1 pass]`, `after=[t1 pass]` → READ `already_green=1`,
   `proven=[]`, `verified=false` and a `test_scaffold` handoff.
6. `before=[t1 fail, t2 pass]`, `after=[t1 pass, t2 fail]` → READ one
   `regression_proven` (t1) and one `regressed` (t2), `verified=false`,
   `regressions=[t2]`.
7. `before=[t1 fail]`, `after=[]` → READ `missing_after`, `verified=false`,
   `trustworthy=false`; add an after-only passing test → READ `new_pass`
   (never counts as proof).
8. `treat_error=false` with a before `error` → READ it no longer counts as a
   failing before state; `treat_skip=fail` → READ a skipped test treated as
   fail; `match_mode=exact` vs `normalized` on "tests/test_x.py::T::t1[2]" →
   READ a match under normalized, an `unknown`/`new_pass` pair under exact.
9. `{"max_tests":1}` with 4 results per side → READ `truncated=true`;
   `before_json="not json"`, a nameless test entry, bad `op`/`match_mode` →
   each READ a clean `success=False`.
10. `{"op":"record"}` a before/after pair then `{"op":"analyze"}` with no
    inputs → READ it scored from stored state; `{"op":"clear"}`,
    `{"list_tabs":true}` → confirm a single proof tab; `{"close_tab":"<id>"}`.

## Owning dept: **dev**

Rationale: it is the coding loop's final verification gate beside `test_report`
(parse one run), `flaky_detector` (cross-run stability) and `change_scorecard`
(commit flags) — tab-state, stdlib, no I/O, no execution, no new shared helper,
and it makes the "is this fix actually proven?" decision human-observable in
the simulator. Queue rank: **first in the dev queue**, ahead of the current
pending `complexity_audit` line. Dev has a deep stack of locate/gate/commit
apps, but none checks the *causal link* between a fix and a test result, so an
already-green test or a still-red test ships as "verified" and the agent
re-derives the before/after comparison by eye each turn (VISION.md lens #3).
It does not overlap `change_scorecard` (no before/after transition),
`flaky_detector` (stability, not fix proof), `test_report` (one run),
`test_scaffold` (authors skeletons), `bug_repro` (repro sketch) or
`patch_sketch` (diff sketch). Proposed by ideate 2026-11-18.
