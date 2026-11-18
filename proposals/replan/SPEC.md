# Proposal: `replan` (media)

Status: accepted by gate (2026-11-18) — built by dept/media and merged to main by gate (2026-11-18); live in `apps/replan/`. See `proposals/README.md`.

## Purpose (the weakness)

The compose stack can build, validate, execute, secure, score and undo a plan,
but it cannot **rewrite the remaining plan when reality diverges**:

1. **Recovery only continues or undoes the old plan.** `failure_recovery`
   picks retry/fallback/skip/abort for a failed app; `run_checkpoint.resume`
   restarts the saved plan with a completed-set; `rollback_plan` emits a
   reverse-order compensation plan. None synthesizes a *new* remaining-step
   plan that still reaches the original goal given what already succeeded.
2. **The "replan" options are hints, not plans.** `goal_gate` has
   `on_unmet=replan` but emits only a next-action string; `criterion_trace`
   emits a redo_queue of responsible steps, and `plan_drift` reports the first
   divergence — but neither produces a corrected step list. `capability_match`
   builds a fresh shortlist that ignores work already done. Pending
   `goal_decompose` decomposes fresh goals, not live partial states.
3. **Agents replay or improvise.** When step 4 of 6 fails, the agent either
   re-runs the whole recipe (burning budget and re-triggering non-idempotent
   effects that `effect_audit` warned about) or hand-writes the remainder each
   turn and re-breaks the dependency order — the same waste VISION.md lens #3
   flags everywhere else.

`replan` is a deterministic, offline **adaptive mid-run replanner**. Given the
original goal (a `goal_gate`/`goal_decompose` criteria set or free text), the
planned step list (`workflow`/`plan_validate` shape), a run trace
(`run_log`/`plan_drift` shape: `{label, app_id?, status?, ...}`), and optional
`cards` (handoff_card values), `effects` (effect_audit flags) and `catalog`
(capability_match-shaped app descriptors), it aligns trace to plan, classifies
each step `completed_ok` / `failed` / `skipped` / `not_started`, keeps completed
work, retains failed steps with a repair rationale (or replaces them with the
best catalog app whose descriptor tokens cover the still-unmet goal criteria),
preserves the declared dependency order (`{{label.field}}` produces/consumes
convention from `step_orderer`), and emits a fresh `remaining_steps` list ready
for `plan_validate` / `workflow`, plus `dropped`/`retained`/`added` rows,
`gaps` (criteria no remaining step covers — never a fabricated pass), a `ready`
flag, a `rationale` and ready-to-paste handoffs to `run_checkpoint.save`,
`goal_gate.capture` and `step_check`. `op=plan` computes from supplied data,
`op=set` stores a snapshot in tab state, `op=run` re-plans stored data,
`list`/`clear` manage it.

Stdlib `json`/`re`/`collections`, tab-state, no network/file/shell I/O, no
execution — it only reasons over supplied plans/traces and emits params.
Distinct from `failure_recovery` (retry policy, no new plan), `rollback_plan`
(undo, not forward), `run_checkpoint` (resume old plan), `plan_drift`
(detect only), `criterion_trace` (diagnose only), `goal_decompose` (fresh goals),
`capability_match` (fresh shortlist ignoring progress) and `step_orderer`
(order a given list, no goal/recovery logic).

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "replan",
    "name": "Replan",
    "description": (
        "Deterministic offline adaptive mid-run replanner for composed runs: "
        "align a run trace to the original plan, keep completed work, repair or "
        "replace failed steps from an optional app catalog, preserve dependency "
        "order, and emit a fresh remaining-step list with dropped/retained/added "
        "rows, uncovered-goal gaps, a ready flag and ready-to-paste "
        "plan_validate / workflow / run_checkpoint / goal_gate handoffs. Stdlib, "
        "tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔁",
    "parameters": [
        {"name": "op", "type": "string", "description": "plan|set|run|list|clear (default plan). plan recomputes from supplied data; set stores a snapshot; run re-plans stored data.", "required": False, "default": "plan", "enum": ["plan", "set", "run", "list", "clear"]},
        {"name": "goal", "type": "string", "description": "JSON goal spec {id?,text,criteria:[{id,label?,check?}]} (goal_gate shape) or free-text goal.", "required": False, "default": ""},
        {"name": "plan", "type": "string", "description": "JSON planned step list [{label,app_id?,params?,produces?,consumes?}] (workflow/plan_validate shape). A JSON string is also accepted.", "required": False, "default": "[]"},
        {"name": "trace", "type": "string", "description": "JSON run trace [{label,app_id?,status?,turn?,summary?}] (run_log/plan_drift shape). A JSON string is also accepted.", "required": False, "default": "[]"},
        {"name": "criteria_status", "type": "string", "description": "Optional JSON {criterion_id: satisfied|partial|unsatisfied|unknown} (goal_gate.eval or criterion_trace rows).", "required": False, "default": "{}"},
        {"name": "cards", "type": "string", "description": "Optional JSON map of produced handoff_card values; seeds {{label.field}} tokens already satisfied.", "required": False, "default": "{}"},
        {"name": "effects", "type": "string", "description": "Optional JSON {label: replay_safe|irreversible|unknown} (effect_audit shape); irreversible completed steps are never re-added.", "required": False, "default": "{}"},
        {"name": "catalog", "type": "string", "description": "Optional JSON list of {app_id,name?,description?,dept?} app descriptors (capability_match shape) for replacement selection.", "required": False, "default": "[]"},
        {"name": "snapshot", "type": "string", "description": "For set: JSON {name?,goal,plan,trace,criteria_status?,cards?,effects?,catalog?} stored in tab state.", "required": False},
        {"name": "name", "type": "string", "description": "Snapshot name for set/run/list/clear (empty = current).", "required": False, "default": ""},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the snapshot registry {snapshots,current}; wins over tab state when supplied.", "required": False},
        {"name": "preserve_completed", "type": "boolean", "description": "Keep completed_ok steps out of the remaining plan (default true).", "required": False, "default": True},
        {"name": "allow_replace", "type": "boolean", "description": "Replace failed steps with a catalog app when one covers their goal gap (default true).", "required": False, "default": True},
        {"name": "max_steps", "type": "integer", "description": "Max planned/trace steps consumed (1-50, default 20).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "description": "Max rows per list output (1-50, default 20).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per text/reason/hint char cap (1-500, default 300).", "required": False, "default": 300},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (a plan with gaps is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "snapshot_name", "type": "string", "description": "Snapshot scored (or empty for inline plan).", "required": False},
        {"name": "ready", "type": "boolean", "description": "True when a non-empty remaining plan covers every unsatisfied/unknown criterion.", "required": True},
        {"name": "plan_count", "type": "integer", "description": "Planned steps consumed.", "required": False},
        {"name": "completed_count", "type": "integer", "description": "Steps classified completed_ok and kept/dropped.", "required": False},
        {"name": "failed_count", "type": "integer", "description": "Steps classified failed in the trace.", "required": False},
        {"name": "retained_count", "type": "integer", "description": "Failed/skipped steps kept in the remaining plan.", "required": False},
        {"name": "replacement_count", "type": "integer", "description": "Failed steps replaced by a catalog app.", "required": False},
        {"name": "dropped_count", "type": "integer", "description": "Completed steps removed from the remaining plan.", "required": False},
        {"name": "remaining_steps", "type": "string", "description": "Capped JSON step list in dependency order, ready for plan_validate / workflow.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{label,app_id,status,action,reason}] rows, one per input step.", "required": False},
        {"name": "replacements", "type": "list", "description": "Capped [{failed_step,new_app_id,reason}] rows.", "required": False},
        {"name": "gaps", "type": "list", "description": "Capped criterion ids still uncovered by the remaining plan (never a guessed pass).", "required": False},
        {"name": "rationale", "type": "string", "description": "Capped human-readable summary of what was kept, dropped and replaced and why.", "required": False},
        {"name": "next_hint", "type": "string", "description": "Ready-to-paste plan_validate / workflow / run_checkpoint.save / goal_gate.capture params.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when steps/rows/tokens/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, empty goal/plan, bad caps or unknown op.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the replan (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped JSON snapshot registry; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "preserve_completed", "type": "boolean", "label": "Preserve Completed", "description": "Keep completed_ok steps out of the remaining plan.", "required": False, "default": True},
        {"name": "allow_replace", "type": "boolean", "label": "Allow Replace", "description": "Replace failed steps with a catalog app when it covers the gap.", "required": False, "default": True},
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Maximum planned/trace steps consumed (1-50).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum rows per list output (1-50).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/reason/hint char cap (1-500).", "required": False, "default": 300},
    ],
}
```

## Handler plan (`handler.py`)

- Class `ReplanHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`/`collections`. No cross-app imports, no core edits, no
  file/shell/network I/O, no execution — it only reasons over supplied
  plan/trace data and emits params.
- **State:** stored snapshots live in this app's own tab via `_update_tabs`
  (tab-authoritative — no new module global, no #115 instance); `state_json` is
  an explicit seed/transplant for self-tab read-back. `op=clear` resets.
  Harness keys trusted; caps via `ctx.get_app_config` (`_app_config_from`) with
  in-action fallback.
- **Align & classify (deterministic):** index the trace by `label` (fallback
  `app_id + turn`), align to each planned step, and classify `completed_ok`
  (trace status in ok/done/success/passed), `failed` (fail/error/blocked),
  `skipped`, or `not_started` (no trace row). A trace row with no plan label is
  an `added` row (kept as a completed fact, never silently dropped). All loops
  bounded by `max_steps`.
- **Build the remaining plan:** with `preserve_completed=true`, drop
  `completed_ok` steps whose declared effects are replay-safe/unknown; never
  drop an irreversible completed step's *effect* (do not re-add it). Retain
  `failed`/`skipped`/`not_started` steps in their original relative order;
  attach a fixed repair reason. With `allow_replace=true`, for each failed step
  score `catalog` descriptors by token overlap with that step's unmet criterion
  labels/text (reuse the documented `capability_match` scoring convention) and
  substitute the best above a fixed floor, recording a `replacements` row;
  never substitute an app already marked irreversible-completed. Re-run the
  `step_orderer` produces/consumes token convention over the kept steps to
  preserve a valid dependency order (stable tie-break). Tokens satisfied by
  `cards` are treated as seeds, never `unresolved`.
- **Goal coverage & handoffs:** a criterion is *covered* if an explicit
  `{criterion_id:[step,...]}` link names a remaining step, else by token overlap
  between its label/text and a remaining step's `app_id`/`label`/`produces`;
  absence is never a guessed pass — uncovered ids go to `gaps`, and
  `ready = bool(remaining_steps) and not gaps`. `next_hint` = ready-to-paste
  `plan_validate.params` + `workflow(recipe=custom).steps` (plus a
  `run_checkpoint.save` / `goal_gate.capture` sketch to snapshot the new plan).
  An empty remaining plan with no gaps yields a short "goal already met"
  confirmation.
- **generate_interface:** `interface.build_interface` — header
  `[replan] (label)`, line `Steps: <p>  Done: <d>  Failed: <f>  Replacements: <r>  Gaps: <g>  Ready: <bool>`,
  capped `<label> <status> -> <action> (<reason>)` rows, capped `Gaps:` /
  `Next:` lines via `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"goal":"...","plan":[...],"trace":[...]}`.
- **get_action_summary:** `replan: <op> -> steps=<p> remaining=<n> replacements=<r> gaps=<g> ready=<bool>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  network/file/shell I/O, no execution, no secrets; bounded
  steps/rows/tokens/chars; never mutates or runs another app, never claims a
  criterion covered without evidence. No new shared helper (reuses
  `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `replan`,
   `plan_validate`, `workflow`, `goal_gate`, `criterion_trace`, `run_checkpoint`,
   `effect_audit`.
2. `{"open_app":"replan","params":{}}` → READ header + "provide goal/plan/trace"
   hint.
3. `plan` a 5-step plan where steps 1-2 are `completed_ok` in the trace, step 3
   is `failed`, steps 4-5 `not_started` → READ `plan_count=5`,
   `completed_count=2`, `failed_count=1`, `dropped_count=2`, `retained_count=3`,
   `remaining_steps` containing only steps 3-5 in order, and `rows` classifying
   each step.
4. Paste `remaining_steps` into `plan_validate` → READ accepted params; paste
   into `workflow(recipe=custom)` → READ accepted steps.
5. Replacement path: supply a `catalog` with an app whose name/description
   tokens cover the failed step's unmet criterion → READ a `replacements` row
   naming the new app, its reason, and `replacement_count=1`; with
   `allow_replace=false` → READ the failed step retained unchanged.
6. `effects={"s2":"irreversible"}` with s2 completed → READ s2's effect not
   re-added even under a replan that would otherwise re-run early steps.
7. `criteria_status={"c1":"satisfied","c2":"unsatisfied","c3":"unknown"}` with
   the remaining plan covering c2/c3 but not c1 → READ `gaps` empty and
   `ready=true`; remove the step covering c3 → READ `gaps` containing c3 and
   `ready=false` (absence never a guessed pass).
8. `cards` seeding a `{{s2.value}}` token → READ the token treated as a seed,
   not `unresolved`; a declared `produces`/`consumes` pair forcing order → READ
   the remaining steps topologically ordered.
9. Edge/error: malformed JSON, empty goal/plan, bad caps, unknown op → each
   READ a clean `success=False`; `max_steps=2`, `max_rows=1`, `max_chars=6` →
   READ `truncated=true`. A plan whose steps all completed → READ a short
   "goal already met" confirmation and empty `remaining_steps`.
10. READ `next_hint`; paste into `run_checkpoint.save` and `goal_gate.capture`
    → READ accepted params. `set` a named snapshot → READ stored; `run` → READ
    re-planned; `list` → READ it; `clear` → READ empty. `{"list_tabs":true}` →
    confirm a single replan tab; `{"close_tab":"<id>"}` → close it.

## Owning dept: **media**

Rationale: it is the missing *dynamic recomputation* behavior of the compose
stack, beside `plan_drift`, `criterion_trace`, `failure_recovery` and
`run_checkpoint` — offline, deterministic, tab-state, stdlib, no I/O, no
execution, no new shared helper, and it emits params only. Queue rank:
**first in the media queue** — media owns the deepest planning/recovery layer,
yet every app there either continues the old plan, diagnoses divergence or
undoes effects; none writes the new remaining plan from the original goal and
what has already succeeded, so agents replay whole recipes or improvise the
remainder and re-break the order each turn (VISION.md lens #3). It does not
overlap `failure_recovery` (retry policy), `rollback_plan` (undo),
`run_checkpoint` (resume old), `plan_drift` (detect), `criterion_trace`
(diagnose), `goal_decompose` (fresh goals), `capability_match` (fresh shortlist)
or `step_orderer` (order a given list). Proposed by ideate 2026-11-18.
