# Proposal: `criterion_trace` (media)

Status: accepted by gate (2026-11-18) — built by dept/media (commit 544be35) and merged to main by gate (2026-11-18); live in `apps/criterion_trace/`, checked off in `BATCH-QUEUE.md` and listed in README (108 apps). See `proposals/README.md`.

## Purpose (the weakness)

"Composing existing apps" is where agents are weakest, and the compose stack now
plans, rehearses, executes, traces and finally *scores* a run — but it cannot
explain **why a particular acceptance criterion failed, or which step to redo**.
Concretely:

1. **`done=false` is a dead end.** `goal_gate` emits an `unmet` criterion id and
   a generic `next_hint` (`replan|resume|refine_question|report`), `run_log`
   holds the ordered step trace, and `step_check` holds per-step pass/fail rows.
   Nothing joins them: when a criterion is unmet, the agent re-reads all three
   tabs by eye and guesses which step was responsible (VISION.md lens #3 —
   every wasted token is paid on EVERY turn), often replaying the whole plan
   rather than the one step that missed.
2. **No criterion→evidence ownership.** `plan_drift` compares the *planned*
   step list with the *actual* trace (order/skips/adds), not the goal's criteria
   with the observations supposed to satisfy them. A criterion with no owning
   step is invisible until the final score, and a criterion silently satisfied
   by an ad-hoc step is never credited to a reusable recipe step.
3. **No human-inspectable diagnosis.** A person stepping into the simulator
   sees a goal scorecard and a run trace, but no compact line saying "criterion
   C2 → step 'fetch' (partial), C3 → no owning step (unknown); redo: fetch,
   then capture" — the human-drivability rule fails exactly at the repair
   moment.

`criterion_trace` is a read-only, deterministic **criterion→evidence tracer**
for composed runs. Given a `goal_gate`-shaped goal/criteria set, a
`run_log`-shaped trace, optional `step_check` rows and `handoff_card`
observations, plus optional explicit `{criterion_id: [step, ...]}` links, it
matches each criterion to the steps that were supposed to satisfy it, classifies
it `satisfied | partial | unsatisfied | unknown` with a reason and evidence
snippet, emits counts, a `done` flag, an ordered `redo_queue` of responsible
steps, and ready-to-paste handoffs that feed the existing repair apps: a
`run_checkpoint.resume` sketch for the first step to redo, a
`failure_recovery.decide` sketch for a failed step, an `edit_plan` focus hint,
and a `goal_gate.capture` correction to re-score after the redo. `op=trace`
scores supplied data, `op=set_links` stores explicit ownership for future
traces, `list`/`clear` manage state. Stdlib `json`/`re`, tab-state, no I/O, no
execution, no new shared helper.

Distinct from `goal_gate` (scores criteria, never links them to steps),
`run_log` (records the trace, no criteria), `plan_drift` (plan vs actual order,
not criteria→evidence), `step_check` (one step's result keys/types),
`failure_recovery` (retry policy, no criterion mapping), `run_checkpoint`
(resume point, no diagnosis), `stage_digest` (current tab snapshot) and
`goal_decompose` (authors criteria, never scores or traces them).

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "criterion_trace",
    "name": "Criterion Trace",
    "description": (
        "Read-only criterion-to-evidence tracer for composed runs: join a "
        "goal_gate criteria set to a run_log trace (plus step_check/handoff_card "
        "observations) by explicit links or field-token overlap, classify each "
        "criterion satisfied/partial/unsatisfied/unknown, emit a redo_queue and "
        "ready-to-paste run_checkpoint / failure_recovery / edit_plan / "
        "goal_gate repair handoffs. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔗",
    "parameters": [
        {"name": "op", "type": "string", "description": "trace|set_links|list|clear (default trace). trace scores supplied data; set_links stores explicit criterion->step ownership.", "required": False, "default": "trace", "enum": ["trace", "set_links", "list", "clear"]},
        {"name": "goal_json", "type": "string", "description": "goal_gate shape: {text?, criteria:[{id,condition,source?,field?,value?}]} (condition from eq/ne/contains/gt/lt/exists/non_empty/count_at_least).", "required": False, "default": "{}"},
        {"name": "trace_json", "type": "string", "description": "run_log shape: {run?, steps:[{step,app_id?,status?,summary?,fields?}]} in execution order.", "required": False, "default": "{}"},
        {"name": "checks_json", "type": "string", "description": "Optional step_check rows [{label,passed,issues?,binding?}] refining step status.", "required": False, "default": "[]"},
        {"name": "cards_json", "type": "string", "description": "Optional handoff_card values [{name,value}] supplying observed criterion fields.", "required": False, "default": "[]"},
        {"name": "links_json", "type": "string", "description": "Explicit {criterion_id:[step_label,...]} ownership map (op=set_links stores it; trace also accepts it inline).", "required": False, "default": "{}"},
        {"name": "min_overlap", "type": "integer", "description": "Min shared field-name tokens for an implicit criterion->step match (1-6, default 1).", "required": False, "default": 1},
        {"name": "max_rows", "type": "integer", "description": "Max criterion/evidence rows emitted (1-40, default 20).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per evidence/reason char cap (1-400, default 180).", "required": False, "default": 180},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op completed (unmet criteria are a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{id,verdict,matched_steps,evidence,reason}] rows in criterion order.", "required": False},
        {"name": "counts", "type": "object", "description": "{satisfied,partial,unsatisfied,unknown} verdict counts.", "required": False},
        {"name": "done", "type": "boolean", "description": "True when every criterion is satisfied (no partial/unsatisfied/unknown).", "required": True},
        {"name": "score", "type": "float", "description": "satisfied / total criteria (0-1); never guesses a satisfied verdict.", "required": False},
        {"name": "redo_queue", "type": "list", "description": "Capped [{step,app_id,reason,criterion_ids}] in trace order for steps owning unsatisfied/partial criteria.", "required": False},
        {"name": "orphan_criteria", "type": "list", "description": "Capped criterion ids with no owning step (unknown ownership).", "required": False},
        {"name": "resume_hint", "type": "string", "description": "Ready-to-paste run_checkpoint.resume params for the first redo step.", "required": False},
        {"name": "recovery_hint", "type": "string", "description": "Ready-to-paste failure_recovery.decide params when the redo step has a failed status.", "required": False},
        {"name": "plan_hint", "type": "string", "description": "Ready-to-paste edit_plan params focusing the file/call site behind the redo step.", "required": False},
        {"name": "capture_hint", "type": "string", "description": "Ready-to-paste goal_gate.capture params to re-observe the corrected field after redo.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when criteria/steps/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, bad op/condition/caps, empty goal or trace.", "required": False},
    ],
    "config_schema": [
        {"name": "min_overlap", "type": "integer", "label": "Min Overlap", "description": "Min field-name tokens for an implicit criterion->step match (1-6).", "required": False, "default": 1},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max criterion/evidence rows emitted (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per evidence/reason char cap (1-400).", "required": False, "default": 180},
    ],
}
```

## Handler plan (`handler.py`)

- Class `CriterionTraceHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`. No cross-app imports, no core edits, no file/shell/network
  I/O, no execution — it only *joins supplied JSON* and *emits params*.
- **State:** stored links + last report live in this app's own tab via
  `_update_tabs` (tab-authoritative — no new module global, no #115 instance);
  `op=clear` resets. A `state_json` seed/transplant param may be added at build
  time for self-tab read-back (claim_cluster pattern). Harness keys trusted;
  caps via `ctx.get_app_config` (`_app_config_from`) with in-action fallback.
- **Matching (deterministic, explicit over implicit):** (1) an explicit
  `links_json` entry names owning step labels — highest authority; (2) else a
  criterion's `source.field` / condition token is overlap-matched against each
  step's captured `fields` keys and summary tokens (`min_overlap`); a criterion
  with no match goes to `orphan_criteria` with `verdict=unknown` — never a
  guessed owner. A step's status is refined by a matching `step_check` row
  (`passed` false → failed) and by `cards_json` values supplying the observed
  field.
- **Verdicts (fixed, conservative):** `satisfied` only when an observed value is
  present and the condition evaluates true (same vocabulary as `goal_gate`:
  eq/ne/contains/gt/lt/exists/non_empty/count_at_least); `partial` when the
  owning step ran but the observed value is missing or only some sub-fields
  match; `unsatisfied` when the owning step is present but its observed value
  evaluates false or the step failed; `unknown` when there is no owning step or
  no observable value. Absence is never read as satisfied.
- **Repair handoffs:** `redo_queue` is the stable, de-duplicated list of steps
  owning `unsatisfied`/`partial` criteria in original trace order, each carrying
  the criterion ids it must re-satisfy. `resume_hint` = `run_checkpoint.resume`
  for the first redo step; `recovery_hint` = `failure_recovery.decide` when that
  step has a failed status; `plan_hint` = `edit_plan` focus from the step's
  `app_id`/summary; `capture_hint` = `goal_gate.capture` for the corrected field.
  When `done=true`, hints are omitted and the report says so — observe, don't
  assert.
- **generate_interface:** `interface.build_interface` — header
  `[criterion_trace] (label)`, line `Criteria: <n>  Satisfied: <s>  Partial: <p>  Unsatisfied: <u>  Unknown: <q>  Done: <bool>`,
  capped `<id> <verdict> <- <steps> — <reason>` rows, capped `Redo:` /
  `Orphan:` lines and a capped `Next:` line via `output.truncate_lines`
  (~50 lines). Empty hint: `execute with {"goal_json":{...},"trace_json":{...}}`.
- **get_action_summary:** `criterion_trace: <op> -> criteria=<n> done=<bool> redo=<r>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  network/file/shell I/O, no execution, no secrets; bounded
  criteria/steps/rows/chars; never mutates or runs another app. No new shared
  helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `criterion_trace`,
   `goal_gate`, `run_log`, `step_check`, `handoff_card`, `run_checkpoint`,
   `failure_recovery`, `edit_plan`.
2. `{"open_app":"criterion_trace","params":{}}` → READ header + "provide goal_json and trace_json" hint.
3. `trace` with three criteria (C1 `non_empty` on `answer`, C2 `eq` on `status`
   with value `ok`, C3 `exists` on `ticket`) and three `run_log` steps
   (`draft` fields `{answer:"..."}`, `verify` fields `{status:"pending"}`,
   `publish` with no relevant field) → READ `rows`: C1 satisfied←draft, C2
   unsatisfied←verify (evidence `status=pending`), C3 unknown (orphan);
   READ `counts`, `done=false`, `score`, `redo_queue=[verify]`, `orphan_criteria=[C3]`.
4. READ `resume_hint`, `recovery_hint`, `plan_hint`, `capture_hint`; paste them
   into `run_checkpoint`, `failure_recovery`, `edit_plan`, `goal_gate` → READ
   accepted params / a resumed step / a `goal_gate.capture` snapshot.
5. `set_links` `{"C3":["publish"]}` then re-`trace` with `publish` fields
   `{ticket:"T-1"}` → READ C3 satisfied and `done=true` with no redo_queue.
6. Partial path: an owning step ran but its captured field is absent → READ
   `partial` verdict and the step in `redo_queue` (not silently satisfied).
7. Failure path: a matching `step_check` row has `passed=false` → READ the step
   as unsatisfied and a `failure_recovery.decide` `recovery_hint`.
8. Edge/error: empty `trace_json` → READ all criteria `unknown`, `done=false`,
   clean handoffs omitted; malformed `goal_json`, bad `op`, bad condition,
   empty goal → each READ a clean `success=False`; `max_rows=1`,
   `max_chars=8` → READ `truncated=true`.
9. `op=list` → READ the last report; `op=clear` → READ empty.
10. `{"list_tabs":true}` → confirm a single criterion-trace tab;
    `{"close_tab":"<id>"}` → close it.

## Owning dept: **media**

Rationale: it is compose-loop repair beside `goal_gate`, `run_log`,
`plan_drift` and `run_checkpoint` — tab-state, stdlib, no I/O, no execution, no
new shared helper, and it emits params only. Queue rank: **first in the media
queue** (ahead of the still-pending `plan_drift` line) — media's compose stack
can score a failed run but cannot say which step caused which unmet criterion,
so the agent replays the whole plan or guesses the repair each turn. This cheap
diagnostic join turns `done=false` into a concrete redo step for the existing
recovery apps. It does not overlap `goal_gate` (scoring, no ownership),
`run_log` (trace, no criteria), `plan_drift` (plan vs actual order),
`step_check` (one step's shape), `failure_recovery` (retry policy),
`run_checkpoint` (resume point), `stage_digest` (tab snapshot) or
`goal_decompose` (criteria authoring). Proposed by ideate 2026-11-18.
