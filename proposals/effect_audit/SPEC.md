# Proposal: `effect_audit` (media)

Status: accepted by gate (2026-11-18) — built by dept/media (commit c5198c4; media-check #6715 3/3 PASS) and merged to main by gate (2026-11-18, merge 65c1586); live in `apps/effect_audit/`, checked off in `BATCH-QUEUE.md` and listed in README. See `proposals/README.md`.

## Purpose (the weakness)
"Composing existing apps" is where agents are weakest, and the compose stack
now plans, validates, rehearses, routes, repeats, checkpoints, budgets and
recovers — but it is **side-effect blind**. `run_checkpoint` records which steps
*completed* and `failure_recovery` decides retry/fallback on a *failed* step,
yet neither distinguishes a read-only step from one that wrote a file, committed
git, sent a webhook or set an alarm.

1. **A half-finished run leaves irreversible effects with no record.** If step 6
   (`notify.send` / `git commit` / `write_to_file` / `reminder.set`) succeeds and
   step 7 fails, `failure_recovery` will happily retry step 7, and
   `run_checkpoint.resume` starts at step 7 — nobody notices that step 6 already
   posted the webhook or pushed the commit. A retry of a non-idempotent step
   duplicates the side effect.
2. **Replay is assumed safe.** `loop_control` and `failure_recovery` re-run
   steps, and `run_checkpoint` resumes them, all on the assumption that a step
   can be replayed. For `notify.flush`, `git commit` or `write_to_file` that
   assumption is false, and the duplicate is only discovered by a human reading
   the downstream system.
3. **No human-inspectable effect plan.** A person stepping into the simulator
   sees a step list but no "these steps mutate the world, these are replay-safe,
   here is where a failure becomes unrecoverable" view — exactly where VISION.md
   asks agents to be "safe by default: confirmations honored".

`effect_audit` is a deterministic, read-only, tab-state **side-effect classifier
and rollback-safety planner** for composed runs: given a capped step list
(`{label, app_id?, op?, params?, confirm?}`) and an optional effect table,
classify each step as `read_only` / `guarded_write` / `external_effect` /
`irreversible`, flag non-idempotent steps, compute the earliest
`point_of_no_return` (first irreversible/external step), and emit capped rows,
counts, a `replay_safe` flag and ready-to-paste `run_checkpoint` /
`failure_recovery` / `branch_gate` next actions. Stdlib `json`/`re`, no I/O, no
execution, fully human-observable. It is the compose-loop analogue of
`dep_guard` (policy over imports); distinct from `run_checkpoint` (completed-set
resume), `failure_recovery` (per-step retry policy), `scope_guard` (diff file
membership), `plan_validate` (param shape) and `run_budget` (resource spend).

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "effect_audit",
    "name": "Effect Audit",
    "description": (
        "Read-only side-effect classifier and rollback-safety planner for "
        "composed runs: classify each step as read_only/guarded_write/"
        "external_effect/irreversible, flag non-idempotent steps, find the "
        "earliest point_of_no_return, and emit counts, a replay_safe flag and "
        "ready-to-paste run_checkpoint / failure_recovery / branch_gate params. "
        "Stdlib, tab-state, no execution, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "☣️",
    "parameters": [
        {"name": "op", "type": "string", "description": "audit|clear (default audit).", "required": False, "default": "audit", "enum": ["audit", "clear"]},
        {"name": "steps", "type": "list", "description": "List (or JSON string) of {label, app_id?, op?, params?, confirm?} steps — the workflow/plan_validate convention.", "required": False},
        {"name": "effect_table", "type": "object", "description": "Optional override map {app_id_or_'app.op': 'read_only'|'guarded_write'|'external_effect'|'irreversible'} applied on top of the built-in table.", "required": False},
        {"name": "max_steps", "type": "integer", "description": "Max steps audited (1-60).", "required": False, "default": 30},
        {"name": "max_rows", "type": "integer", "description": "Max rows emitted (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per label/reason char cap (1-500).", "required": False, "default": 240},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a step list was parsed and an effect report emitted.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "step_count", "type": "integer", "description": "Steps audited.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{label,app_id,effect,reason,idempotent,confirm}] rows in step order.", "required": False},
        {"name": "counts", "type": "object", "description": "{read_only,guarded_write,external_effect,irreversible}.", "required": False},
        {"name": "non_idempotent", "type": "list", "description": "Capped labels of steps that must not be blindly replayed.", "required": False},
        {"name": "point_of_no_return", "type": "string", "description": "Label of the earliest irreversible/external step, or empty.", "required": False},
        {"name": "replay_safe", "type": "boolean", "description": "True when no step is irreversible or external (only read_only/guarded_write).", "required": True},
        {"name": "replay_safe_prefix", "type": "list", "description": "Capped labels up to but not including the point_of_no_return.", "required": False},
        {"name": "checkpoint_params", "type": "string", "description": "Capped ready-to-paste run_checkpoint.save params carrying the step list.", "required": False},
        {"name": "recovery_params", "type": "string", "description": "Capped ready-to-paste failure_recovery.define policy (no retry for external/irreversible steps).", "required": False},
        {"name": "branch_params", "type": "string", "description": "Capped ready-to-paste branch_gate.define over the point_of_no_return label.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when steps/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed steps, bad op/caps or invalid effect_table value.", "required": False},
    ],
    "config_schema": [
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Max steps audited (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per label/reason cap (1-500).", "required": False, "default": 240},
    ],
}
```

## Handler plan (`handler.py`)
- Class `EffectAuditHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`. No cross-app imports, no core edits, no file/shell/network
  I/O, no execution, no tab mutation other than its own.
- **State:** last report echoed into this app's own tab via `_update_tabs`
  (tab-authoritative — no new `#115` global); `op=clear` resets. Harness keys
  trusted (#107); caps via `ctx.get_app_config` with in-action fallback.
- **Input:** decode `steps` from a JSON string or native list; cap to
  `max_steps`; accept `params` as an object or JSON string. Each step needs a
  non-empty unique `label` (duplicate → clean error). Char-cap labels/reasons.
  Merge `effect_table` overrides; invalid effect value → clean `success=False`.
  Empty/malformed steps, bad op or bad caps → clean `success=False`, state
  unchanged.
- **Built-in effect table (documented, fixed, overridable):**
  - `external_effect`: `notify.send`, `notify.flush`, `http_api.call`, `feed_reader.poll`
    (outbound network), `reminder.set`, `cron_job.add` (scheduled side effects).
  - `irreversible`: `git.commit`, `write_to_file`, `edit_file`, `patch_apply.apply`,
    `cron_job`/`notify` with confirm - anything that mutates durable state with
    no built-in undo. (A step with `confirm:false` on a guarded write is flagged
    `confirm_missing` in its reason.)
  - `guarded_write`: `write_to_file`/`edit_file`/`patch_apply` when `confirm:true`
    (dry-run/confirm path), `python_sandbox.run` (bounded execution).
  - `read_only`: everything else (`fetch_url`, `web_search`, `html_to_text`,
    `claim_extract`, `source_notebook`, `csv_table`, `data_join`, `test_report`,
    `code_grep`, `code_outline`, all analysis apps, unreviewed `git.status/diff/log`).
  - Match `app.op` first, then `app`; unknown app → `read_only` with an
    `unclassified` reason (never silently assume side effects).
- **Classification:** per step emit `{label, app_id, effect, reason,
  idempotent, confirm}`. `idempotent=false` for `external_effect` and
  `irreversible` (and for `guarded_write` without `confirm`). Counts per effect;
  `non_idempotent` = capped labels with `idempotent=false`.
- **Point of no return:** earliest step whose effect is `irreversible` or
  `external_effect`; `replay_safe` = no such step; `replay_safe_prefix` = labels
  strictly before it (steps that `run_checkpoint.resume`/`failure_recovery` may
  safely replay). Failure at or after the point of no return is a flagged
  `reason` on that row ("effect already applied — do not blind-retry").
- **Ready-to-paste next actions:**
  - `checkpoint_params` = `{"op":"save","name":<auto name>,"steps":<steps>}`
    (the shape `run_checkpoint.save` accepts).
  - `recovery_params` = `{"op":"define","app_id":<top effect app>,"max_attempts":1,
    "on_exhaust":"abort"}` for external/irreversible steps (no silent retry), or
    a normal retry policy when `replay_safe`.
  - `branch_params` = a `branch_gate.define` set whose condition checks a
    `point_of_no_return_done` field so a human gates continuation past it.
- **generate_interface:** `interface.build_interface` — header
  `[effect_audit] (label)`, `Steps: <n>  RO: <r>  GW: <g>  EXT: <e>  IRR: <i>
  Replay-safe: <bool>`, `Point of no return: <label or ->`, capped
  `<effect> <label> — <reason>` rows and a capped `Next:` line via
  `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"op":"audit","steps":[{label,app_id,op,confirm}]}`.
- **get_action_summary:** `effect_audit: <op> -> steps=<n> ext=<e> irr=<i> replay_safe=<bool>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  execution, no files/network/shell I/O, no secrets; bounded steps/rows/chars;
  never mutates another tab or runs a step. No new shared helper (reuses
  `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `effect_audit`,
   `run_checkpoint`, `failure_recovery`, `branch_gate`.
2. `{"open_app":"effect_audit","params":{}}` → READ header + "audit" hint.
3. Audit a mixed 6-step recipe: fetch_url → html_to_text → write_to_file
   (confirm=true) → patch_apply.apply → git.commit → notify.send → READ per-step
   effects, counts, `non_idempotent` naming git.commit + notify.send, and
   `point_of_no_return=git.commit` (the earliest irreversible/external).
4. READ `replay_safe=false`, `replay_safe_prefix` = steps before git.commit, and
   a reason on git.commit/notify.send rows: "effect already applied — do not
   blind-retry".
5. READ `checkpoint_params`, `recovery_params` (max_attempts=1, on_exhaust=abort
   for the effect step) and `branch_params`; paste them into `run_checkpoint` /
   `failure_recovery` / `branch_gate` → READ accepted params.
6. All-read-only recipe (fetch_url, csv_table, data_join, test_report) → READ
   `Replay-safe: yes`, empty `point_of_no_return`, empty `non_idempotent`,
   `replay_safe_prefix` = all steps.
7. Override path: `effect_table={"custom_app.publish":"external_effect"}` → READ
   that step reclassified and the point of no return move; `confirm:false` on
   write_to_file → READ `confirm_missing` in its reason and `idempotent=false`.
8. Caps/edges: 20 steps with `max_steps=16` → READ `truncated=true`; duplicate
   label → READ a clean `success=False`; unknown app → READ `read_only` with an
   `unclassified` reason.
9. Error paths: empty `steps`, malformed JSON, invalid `effect_table` value,
   `{"op":"nope"}` → each READ a clean `success=False`; `{"op":"clear"}` → READ empty.
10. `{"list_tabs":true}` → confirm a single effect-audit tab; `{"close_tab":"<id>"}` → close it.

## Owning dept: **media**
Rationale: it is compose/assembly safety work beside `run_checkpoint`,
`failure_recovery` and `branch_gate`, consumes the step-list convention those
apps already use, and is tab-state only with no I/O or new shared helper. Queue
rank: **first in the media queue, ahead of the existing pending backlog**
(`recipe_capture`/`recipe_match`/`step_orderer`/...) — media carries the deepest
backlog, but every one of those apps assumes replay/resume is safe; this cheap
policy layer is the safety precondition they lack, closing the "side effects
already committed, retry duplicates them" hole that turns a recovered run into
a duplicated webhook or commit. It does not overlap `run_checkpoint` (completed
set, not effect classification), `failure_recovery` (retry policy, not
idempotency), `scope_guard` (diff membership), `plan_validate` (param shape) or
`run_budget` (resource spend).
