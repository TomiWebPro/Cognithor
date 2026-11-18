# Proposal: `plan_drift` (media)

Status: accepted by gate (2026-11-18) — built by dept/media (commit 8888aac) and merged to main by gate (2026-11-18); live in `apps/plan_drift/`, checked off in `BATCH-QUEUE.md` and listed in README (108 apps). See `proposals/README.md`.

## Purpose (the weakness)

A composed run is planned (`capability_match` → `recipe_book` →
`plan_validate` → `step_orderer` → `parallel_planner`), rehearsed
(`plan_dryrun`), routed and executed (`workflow`, `branch_gate`,
`loop_control`), and traced (`run_log`, `run_checkpoint`, `stage_digest`), then
scored on its outcome (`goal_gate`). What nothing does is ask **"did the run
actually follow the plan?"** Concretely:

1. **Deviations are silent.** A `branch_gate` may skip half a plan, a
   `loop_control` retry may reorder or repeat steps, and an agent may add an
   ad-hoc step to recover from a failure. `run_log` records what happened and
   `goal_gate` scores the end state, but neither compares the *actual* trace to
   the *planned* step list, so a run that "succeeded" by deviating is reported
   as if the plan were followed — and the plan that failed is never corrected.
2. **No reusable drift signal.** `effect_audit` classifies step safety,
   `failure_recovery` chooses a retry policy and `context_audit` audits the tab
   set; none of them answers "which planned steps were skipped, which were
   added, and where did order first break?". The agent reconstructs this by eye
   each turn (VISION.md lens #3), and a recipe that drifts every run is never
   fixed.
3. **No human-inspectable adherence view.** A person stepping into a long run
   sees a plan tab and a trace tab but no compact line saying "8 planned, 6
   matched, 1 skipped, 1 added, adherence 0.75, drifted = yes" — the
   human-drivability rule fails exactly at the "what really happened?" moment.

`plan_drift` is a per-agent, tab-state **plan-vs-actual adherence auditor** for
composed runs: `set_plan` a named planned step list (`plan_validate` /
`workflow` shape `{label, app_id?, params?}`), `set_actual` a named execution
trace (`run_log` / `stage_digest` shape `{label, app_id?, status?, turn?}`),
and `analyze` to align steps by label, classify each as
`matched` / `out_of_order` / `skipped` / `added`, and emit an `adherence` score,
a `drifted` flag, `first_divergence`, capped rows and a ready-to-paste handoff:
a `branch_gate.eval` / `failure_recovery` / `run_checkpoint` resume sketch when
drifted, a `goal_gate.capture` + `context_audit` sketch when the plan was
followed. Stdlib `json`/`re`, tab-state, no I/O, no execution, no new shared
helper.

Distinct from `goal_gate` (scores outcome vs acceptance criteria, never
compares to the plan), `run_log` (records a trace, no comparison),
`stage_digest` (summarizes tab contents), `effect_audit` (safety classification,
not adherence), `plan_validate` / `plan_dryrun` (pre-flight shape/params),
`context_audit` (tab hygiene), `claim_drift` (research verdict stability across
turns) and `flaky_detector` (test-status stability across runs).

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "plan_drift",
    "name": "Plan Drift",
    "description": (
        "Compose-loop plan-vs-actual adherence auditor: align a planned step list "
        "with an execution trace by label, classify matched/out_of_order/skipped/"
        "added steps, emit an adherence score, a drifted flag, the first divergence "
        "and a ready-to-paste branch_gate/failure_recovery/goal_gate handoff. "
        "Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧭",
    "parameters": [
        {"name": "op", "type": "string", "description": "set_plan|set_actual|analyze|list|clear (default analyze).", "required": False, "default": "analyze", "enum": ["set_plan", "set_actual", "analyze", "list", "clear"]},
        {"name": "name", "type": "string", "description": "Named plan/trace pair for set/list; default 'default'.", "required": False, "default": "default"},
        {"name": "plan_json", "type": "string", "description": "Planned steps: JSON list of {label, app_id?, params?} or {steps:[...]} (plan_validate/workflow shape).", "required": False, "default": "[]"},
        {"name": "actual_json", "type": "string", "description": "Actual trace: JSON list of {label, app_id?, status?, turn?} or {steps:[...]} (run_log/stage_digest shape).", "required": False, "default": "[]"},
        {"name": "match_mode", "type": "string", "description": "label|app_and_label step alignment (default label).", "required": False, "default": "label", "enum": ["label", "app_and_label"]},
        {"name": "count_reorder", "type": "boolean", "description": "Count order changes as drift (default true).", "required": False, "default": True},
        {"name": "ignore_labels", "type": "string", "description": "JSON list of step labels to ignore (bookkeeping steps), default [].", "required": False, "default": "[]"},
        {"name": "max_steps", "type": "integer", "description": "Max steps consumed per side (1-60, default 30).", "required": False, "default": 30},
        {"name": "max_rows", "type": "integer", "description": "Max alignment rows emitted (1-60, default 30).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per label/reason/hint char cap (1-500, default 240).", "required": False, "default": 240},
        {"name": "state_json", "type": "string", "description": "Optional state seed/transplant for named plan/trace pairs (self-tab authoritative).", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op completed (drifted is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Named plan/trace pair used/affected.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{label, planned_index, actual_index, app, verdict, reason}] rows in plan order, then added steps.", "required": False},
        {"name": "counts", "type": "object", "description": "{matched, out_of_order, skipped, added, planned, actual} counts.", "required": False},
        {"name": "adherence", "type": "float", "description": "matched-in-order / max(1, planned steps after ignores), 0-1.", "required": False},
        {"name": "drifted", "type": "boolean", "description": "True when any skipped, added or out_of_order step exists.", "required": True},
        {"name": "first_divergence", "type": "object", "description": "First non-matched {label, verdict, reason} in plan order, or null.", "required": False},
        {"name": "skipped", "type": "list", "description": "Planned labels with no matching actual step.", "required": False},
        {"name": "added", "type": "list", "description": "Actual labels with no matching planned step.", "required": False},
        {"name": "next_action", "type": "string", "description": "Ready-to-paste branch_gate.eval / failure_recovery / run_checkpoint resume sketch when drifted; goal_gate.capture + context_audit sketch when not.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when steps/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, empty steps, bad op/caps/match_mode.", "required": False},
    ],
    "config_schema": [
        {"name": "match_mode", "type": "string", "label": "Match Mode", "description": "label|app_and_label step alignment.", "required": False, "default": "label"},
        {"name": "count_reorder", "type": "boolean", "label": "Count Reorder", "description": "Count order changes as drift.", "required": False, "default": True},
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Max steps per side (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/hint char cap (1-500).", "required": False, "default": 240},
    ],
}
```

## Handler plan (`handler.py`)

- Class `PlanDriftHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`. No cross-app imports, no core edits, no file/shell/network
  I/O, no execution — it only *aligns supplied step lists* and *emits params*.
- **State:** named plan/trace pairs live in this app's own tab via `_update_tabs`
  (tab-authoritative — no new module global, no #115 instance); `state_json`
  seeds/transplants; `op=clear` resets. Harness keys trusted (#107); caps via
  `ctx.get_app_config` (`_app_config_from`) with in-action fallback. `set_plan` /
  `set_actual` validate and store one side; `analyze` uses `plan_json` /
  `actual_json` when supplied, else the stored pair.
- **Decode + normalize:** accept either side as a JSON string or native value —
  a bare list of step dicts or `{steps:[...]}`. Normalize `label` (strip
  whitespace, lowercase) and, for `app_and_label`, `app_id`. Cap `max_steps`,
  drop steps with no label, and remove labels in `ignore_labels`. A step's
  declared position is its 1-based index after filtering.
- **Alignment (deterministic):** for each planned step, find the first unused
  actual step with the same key (label, or app_id+label). If found: `matched`
  when its position is >= the last matched actual position, else `out_of_order`
  (fixed reason "actual step ran earlier than its plan position"). If not found:
  `skipped`. Any unused actual step is `added`. `count_reorder=false` downgrades
  `out_of_order` rows to `matched`. Emit rows in plan order, then added steps.
- **Verdict:** `adherence = matched / max(1, planned)`; `drifted = (skipped or
  added or out_of_order)`; `first_divergence` is the first non-matched row.
  Empty plan yields a clean `drifted=false`, `adherence=0` result with a
  `set_plan` hint (never fabricate a missing plan). Empty actual with a plan
  yields all steps `skipped`, `drifted=true`.
- **Handoff:** when drifted, `next_action` is a `branch_gate.eval` sketch over
  the first divergence (to explain a conditional branch), a
  `failure_recovery`/`run_checkpoint` resume sketch (to continue from the last
  matched step) and a `context_audit` hint; when not drifted, a
  `goal_gate.capture` sketch using the actual trace plus a `context_audit`
  hint. This explains and resumes drift rather than rerunning the plan —
  observe, don't assert.
- **generate_interface:** `interface.build_interface` — header
  `[plan_drift] (label)`, line
  `Plan: P  Actual: A  Matched: M  Skipped: S  Added: +A  Reordered: R  Adherence: <0-1>  Drifted: <bool>`,
  capped `<label> <planned#/actual#> <verdict> — <reason>` rows and a `Next:`
  line via `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"plan_json":"[{\"label\":\"search\"},{\"label\":\"draft\"}]","actual_json":"[{\"label\":\"search\"},{\"label\":\"draft\"}]"}`.
- **get_action_summary:** `plan_drift: <op> -> adherence=<0-1> skipped=S added=A drifted=<bool>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  network/filesystem/shell I/O, no execution, no secrets; bounded
  steps/rows/chars; never mutates or runs another app. No new shared helper
  (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `plan_drift`,
   `plan_validate`, `branch_gate`, `failure_recovery`, `run_checkpoint`,
   `goal_gate`, `context_audit`.
2. `{"open_app":"plan_drift","params":{}}` → READ header + "plan/actual" hint.
3. Identical plan and actual (`s1`, `s2`, `s3`) → `analyze` → READ three
   `matched` rows, `adherence=1.0`, `drifted=false`, `first_divergence=null`
   and the `goal_gate.capture` + `context_audit` `next_action`.
4. Paste the `goal_gate.capture` hint → READ accepted observation; paste the
   `context_audit` hint → READ its tab descriptors.
5. Actual missing `s2` → READ `s2 skipped`, `adherence≈0.67`, `drifted=true`,
   `first_divergence={s2, skipped, ...}` and a `branch_gate.eval` /
   `failure_recovery` / `run_checkpoint` resume handoff.
6. Actual adds an unplanned `s4` → READ one `added` row and `added=[s4]`.
7. Actual order `s2, s1, s3` → READ `s2 matched`, `s1 out_of_order`,
   `first_divergence={s1, out_of_order, ...}`; with `count_reorder=false` →
   READ both rows `matched`, `drifted=false`.
8. `match_mode=app_and_label` with the same label but different `app_id` →
   READ a skipped+added pair; `ignore_labels='["s3"]'` → READ `planned=2`.
9. `{"max_steps":2}` on a 5-step plan → READ `truncated=true`;
   `plan_json="not json"`, an actual step with no label, bad `op`/
   `match_mode` → each READ a clean `success=False`.
10. `set_plan` + `set_actual` then `analyze` with no JSON → READ it scored from
    stored state; `{"op":"clear"}`, `{"list_tabs":true}` → confirm a single
    drift tab; `{"close_tab":"<id>"}` → close loop.

## Owning dept: **media**

Rationale: it is the compose loop's plan-vs-actual verifier beside `run_log`
(trace), `goal_gate` (outcome) and `context_audit` (tab hygiene) — tab-state,
stdlib, no I/O, no execution, no new shared helper, and it makes "did we
follow the plan?" human-observable in the simulator. Queue rank: **first in the
media queue**, ahead of the current pending `plan_policy_gate` and
`rollback_plan` lines. Media carries the deepest compose stack, but every
app there either builds, validates, executes, secures or scores a plan — none
compares the planned step list with the actual trace, so a run that succeeds by
skipping/reordering steps is reported as if the plan were followed and a
chronically drifting recipe is never corrected (VISION.md lens #3). It does not
overlap `goal_gate` (outcome, not plan adherence), `run_log` (no comparison),
`stage_digest` (tab content), `effect_audit` (safety, not adherence),
`plan_validate`/`plan_dryrun` (pre-flight), `context_audit` (tab hygiene),
`claim_drift` (research verdicts) or `flaky_detector` (test statuses).
Proposed by ideate 2026-11-18.
