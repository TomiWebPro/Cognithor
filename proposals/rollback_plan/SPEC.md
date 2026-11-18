# Proposal: `rollback_plan` (media)

Status: accepted by gate (2026-11-18) — built by dept/media (commit 78c068c) and merged to main by gate (2026-11-18, merge e3457f2); live in `apps/rollback_plan/`, checked off in `BATCH-QUEUE.md` and listed in README (102 apps). media-check #6891 PASS verified manifest/handler + open→execute→READ context with no simulator drift; gate's post-merge `tests/sim_observe.py` ran clean (exit 0, all manifests OK, 102-app catalog incl. rollback_plan) as final proof. See `proposals/README.md`.

## Purpose (the weakness)

"Composing existing apps" is where agents are weakest, and the compose stack
now plans, orders, validates, rehearses, binds, gates, fans out, collects,
budgets, checkpoints and recovers — but it is still **undo-blind**.
`effect_audit` (just ranked) classifies each step as `read_only` /
`guarded_write` / `external_effect` / `irreversible`, flags non-idempotent
steps and finds the `point_of_no_return`, and it already warns "effect already
applied — do not blind-retry". Yet it emits no compensation:

1. **A half-finished run leaves effects with no undo plan.** If step 6 posted a
   webhook / committed git / wrote a file and step 7 fails, `failure_recovery`
   will consider retrying step 7 and `run_checkpoint.resume` will start at step
   7 — neither produces the reverse actions needed to bring the world back.
   `effect_audit` records *where* it became unsafe but not *how to unwind*.
2. **Non-idempotent steps get no compensation.** A posted notification or
   pushed commit cannot be "retried"; it needs an inverse (restore prior file
   content, apply an inverse patch) or an explicit human-flagged manual step.
   Nothing in the stack produces that ordered reverse list.
3. **No human-inspectable compensation view.** A person stepping into the
   simulator sees an effect classification but not "if step 7 fails, undo 6
   then 5; step 4 has no automated undo — do it by hand".

`rollback_plan` is a deterministic, read-only **compensation planner** for
composed runs: given a capped step list (`{label, app_id?, op?, params?}` — the
`workflow`/`plan_validate` convention), an optional `effect_audit`-shaped report
and an optional `undo_table` override, build the reverse-order undo plan from a
`fail_at` step back to the start; emit capped rows
`{step, app_id, effect, undo_kind, undo_params?, reason}` where `undo_kind` is
`none` / `restore` / `inverse` / `manual`, a `manual_steps` list, an
`auto_count`, the `point_of_no_return`, a `reversible` flag and a `ready` flag,
plus ready-to-paste `run_checkpoint` / `branch_gate` / `handoff_card` next
actions. It **never fabricates an inverse app-op that does not exist**: where no
real inverse is available it emits a `manual` step with a clear reason. Stdlib
`json`/`re`, tab-state, no I/O, no execution. Distinct from `effect_audit`
(classifies effects, no undo), `failure_recovery` (retry policy, not
compensation), `run_checkpoint` (completed-set resume) and `branch_gate`
(routing a context).

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "rollback_plan",
    "name": "Rollback Plan",
    "description": (
        "Read-only compensation planner for composed runs: from a capped step "
        "list, an optional effect_audit report and an optional undo_table "
        "override, build the reverse-order undo plan from fail_at back to the "
        "start, classifying each undo as none/restore/inverse/manual, with "
        "manual_steps, auto_count, point_of_no_return, reversible and ready "
        "flags and ready-to-paste run_checkpoint / branch_gate / handoff_card "
        "params. Stdlib, tab-state, no execution, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "↩️",
    "parameters": [
        {"name": "op", "type": "string", "description": "plan|clear (default plan).", "required": False, "default": "plan", "enum": ["plan", "clear"]},
        {"name": "steps", "type": "list", "description": "List (or JSON string) of {label, app_id?, op?, params?} steps — the workflow/plan_validate convention. params may carry prior (old content) or undo (inverse patch).", "required": False},
        {"name": "effect_report", "type": "object", "description": "Optional effect_audit-shaped result (rows[{label,effect,idempotent}], point_of_no_return, non_idempotent). Accepts a JSON string too. Without it a minimal built-in effect table is used.", "required": False},
        {"name": "undo_table", "type": "object", "description": "Optional override map {'app.op': 'manual'|'restore'|'inverse' or an undo op string} applied on top of the built-in rules.", "required": False},
        {"name": "fail_at", "type": "string", "description": "Label of the step that failed. Defaults to point_of_no_return when present, else the last step.", "required": False},
        {"name": "max_steps", "type": "integer", "description": "Max steps considered (1-60).", "required": False, "default": 30},
        {"name": "max_rows", "type": "integer", "description": "Max undo rows emitted (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per reason/params char cap (1-500).", "required": False, "default": 240},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a step list was parsed and an undo plan was emitted.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "step_count", "type": "integer", "description": "Steps in the input plan."},
        {"name": "rows", "type": "list", "description": "Capped reverse-order [{step,app_id,effect,undo_kind,undo_params?,reason}] rows from fail_at (exclusive) back to the first step.", "required": False},
        {"name": "manual_steps", "type": "list", "description": "Capped labels whose undo_kind is manual (no safe automated inverse).", "required": False},
        {"name": "auto_count", "type": "integer", "description": "Rows with undo_kind restore or inverse (automated undo available).", "required": False},
        {"name": "point_of_no_return", "type": "string", "description": "The effect report's point_of_no_return label, or empty.", "required": False},
        {"name": "reversible", "type": "boolean", "description": "True when every step before fail_at has an automated undo (no manual steps).", "required": True},
        {"name": "ready", "type": "boolean", "description": "True when the plan is non-empty and has no manual steps (safe to auto-unwind).", "required": False},
        {"name": "plan_params", "type": "string", "description": "Capped ready-to-paste run_checkpoint.save params carrying the undo rows as steps.", "required": False},
        {"name": "gate_params", "type": "string", "description": "Capped ready-to-paste branch_gate.define params gating continuation on manual_steps being cleared by a human.", "required": False},
        {"name": "focus_hint", "type": "string", "description": "Capped ready-to-paste read_from_file / handoff_card.set hint for the first manual step's params.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when steps/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed steps, unknown fail_at, bad op/caps/undo_table.", "required": False},
    ],
    "config_schema": [
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Max steps considered (1-60).", "required": False, "default": 30},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max undo rows emitted (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per reason/params cap (1-500).", "required": False, "default": 240},
    ],
}
```

## Handler plan (`handler.py`)

- Class `RollbackPlanHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`. No cross-app imports, no core edits, no file/shell/network
  I/O, no execution. It emits params only — it never runs an undo.
- **State:** last plan echoed into this app's own tab via `_update_tabs`
  (tab-authoritative); `op=clear` resets. Harness keys trusted; caps via
  `ctx.get_app_config` (i.e. `_app_config_from`) with in-action fallback.
- **Input:** decode `steps` from a JSON string or native list; each step needs a
  non-empty unique `label`. Decode `effect_report` (object or JSON string) and
  `undo_table`; validate its values against `manual|restore|inverse` (or a plain
  op string → treated as `manual` with that op noted). Cap steps to `max_steps`,
  char-cap labels/reasons. `fail_at` must name a step or be empty → clean error
  otherwise. Empty/malformed steps, bad op/caps/undo_table → clean `success=False`,
  state unchanged.
- **Effect resolution:** if `effect_report` is supplied, use its `rows` effect
  labels and `point_of_no_return`; otherwise apply a minimal built-in table
  (`external_effect`: `notify.send`/`http_api.call`/`cron_job.add`/`reminder.set`;
  `irreversible`: `git.commit`/`write_to_file`/`edit_file`/`patch_apply.apply`;
  else `read_only`). Match `app.op` first, then `app`.
- **Undo resolution (documented priority, never invents a missing op):**
  1. `undo_table['app.op']` or `undo_table['app']` override → that kind.
  2. `write_to_file` with `params.prior` → `restore` with ready-to-paste
     `write_to_file` params that restore the prior content (char-capped).
  3. `patch_apply.apply` with `params.undo` → `inverse` with ready-to-paste
     `patch_apply` params applying the inverse diff.
  4. Any `external_effect` or `irreversible` step without a real inverse →
     `manual` with a fixed reason ("no automated inverse — undo by hand").
  5. `read_only` / `guarded_write` → `none` ("no state to unwind").
- **Plan order:** iterate steps strictly before `fail_at` in reverse order
  (the failed step's own effect is assumed already applied and is *not* undone);
  fail_at defaults to `point_of_no_return` or the last step. Cap to `max_rows`.
  `manual_steps` = labels with kind `manual`; `auto_count` = `restore`+`inverse`;
  `reversible` = no manual steps; `ready` = plan non-empty and reversible.
- **Ready-to-paste next actions:** `plan_params` = `run_checkpoint.save` over the
  undo rows; `gate_params` = `branch_gate.define` gating continuation on a
  `manual_steps_cleared` condition when manual steps exist (or a "safe to
  continue" note when reversible); `focus_hint` = `read_from_file` /
  `handoff_card.set` hint for the first manual step's params/values.
- **generate_interface:** `interface.build_interface` — header
  `[rollback_plan] (label)`, `Steps: <n>  Undo: <r>  Auto: <a>  Manual: <m>  Reversible: <bool>`,
  capped `<kind> <step> — <reason>` rows in reverse order and a capped `Next:`
  line via `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"op":"plan","steps":[{label,app_id,op,params?}],"fail_at":"..."}`.
- **get_action_summary:** `rollback_plan: <op> -> steps=<n> undo=<r> auto=<a> manual=<m> reversible=<bool>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  execution, no writes/network/shell I/O, no secrets; bounded steps/rows/chars;
  never mutates another tab nor applies an undo. No new shared helper (reuses
  `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `rollback_plan`,
   `effect_audit`, `run_checkpoint`, `branch_gate`, `write_to_file`,
   `patch_apply`.
2. `{"open_app":"rollback_plan","params":{}}` → READ header + "plan" hint.
3. Plan a 6-step mixed recipe (fetch_url → html_to_text → write_to_file with
   `prior` → patch_apply.apply with `undo` → git.commit → notify.send) with an
   `effect_audit` report whose `point_of_no_return=git.commit` and
   `fail_at=notify.send` → READ reverse `rows` (notify.send → git.commit →
   patch_apply → write_to_file → ...), `manual_steps` naming git.commit and
   notify.send, `reversible=false`, `ready=false`.
4. READ `plan_params`, `gate_params`, `focus_hint`; paste `plan_params` into
   `run_checkpoint` and `gate_params` into `branch_gate` → READ accepted params.
5. Undo override path: `undo_table={"write_to_file":"restore"}` with `prior`
   in that step's params → READ that row become `restore` with ready-to-paste
   `write_to_file` params and `auto_count` increase.
6. All-read-only recipe (fetch_url, csv_table, data_join, test_report) → READ
   `reversible=true`, empty `manual_steps`, `rows` all `undo_kind=none`,
   `ready=false` with a "nothing to unwind" hint.
7. Fail-at path: set `fail_at` to the first step → READ an empty undo plan and
   `reversible=true`.
8. Caps/edges: 20 steps with `max_steps=16`, `max_rows=12` → READ
   `truncated=true` and exactly 12 rows.
9. Error paths: empty `steps`, malformed JSON, unknown `fail_at`,
   `{"op":"nope"}`, bad `undo_table` value → each READ a clean `success=False`;
   `{"op":"clear"}` → READ empty.
10. `{"list_tabs":true}` → confirm a single rollback-plan tab;
    `{"close_tab":"<id>"}` → close it.

## Owning dept: **media**

Rationale: it is compose/assembly safety beside `effect_audit`,
`run_checkpoint`, `failure_recovery` and `branch_gate`, consumes the step-list
convention those apps already use, and is tab-state only with no I/O or new
shared helper. Queue rank: **directly after `effect_audit` in the media queue,
ahead of the remaining recipe backlog** — `effect_audit` is the producer of the
report this app consumes, so it sits first; ranking `rollback_plan` immediately
behind it closes the "effects already applied, retry duplicates them" hole
without putting the consumer ahead of its producer. It does not overlap `effect_audit`
(classification only, no undo), `failure_recovery` (retry policy, not
compensation), `run_checkpoint` (completed-set resume) or `branch_gate`
(context routing). Proposed by ideate 2026-11-18.
