# Proposal: `run_log` (media)

Status: accepted by gate (2026-11-17) — queued in `queues/media.md` and `BATCH-QUEUE.md`; not built yet. See `proposals/README.md`.

## Purpose (the weakness)
The composition stack can plan, validate, fan out and collect: `task_board`
plans, `recipe_book` stores steps, `plan_validate` checks them, `workflow`
fans them into staged tabs, `stage_digest` snapshots the current tabs, and
`handoff_card`/`branch_gate`/`loop_control`/`data_join` move values and control.
What it lacks is a **cumulative execution trace** — a record of what actually
ran and what each step produced. Agents therefore:

1. **Cannot answer "what happened?"** after a run. `stage_digest` is a
   *current-state* snapshot, not history; when a pipeline fails midway the
   agent reconstructs the sequence from the rolling `past_actions` log and
   partial tabs, and often misreports which step failed.
2. **Have no human-auditable trace.** A person stepping into the simulator sees
   the final tabs but not the ordered step→status→summary story of the run,
   which is exactly where composed pipelines go wrong.
3. **Lose earlier iterations of a loop.** `loop_control` repeats steps whose
   tabs are overwritten, so retry outcomes vanish before the run is reported.

`run_log` is a per-agent, append-only **audit ledger held in tab state**:
`start` a named run (goal/recipe), `record` capped `{step, app_id, status,
summary, tab_ref}` entries, `finish` with an outcome, and `report` a compact
trace with a failure list and counts. It is deliberately distinct from
`stage_digest` (a snapshot of *open* tabs) and `task_board` (a *future* plan
checklist): `run_log` is *past execution history*. Read-only on other tabs,
stdlib, no I/O, fully human-observable in the simulator.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "run_log",
    "name": "Run Log",
    "description": (
        "Per-agent tab-state execution ledger for composed runs: start/record/"
        "finish/report a named run's ordered steps with status and summary, "
        "emit a compact trace, failure list and counts. No I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧾",
    "parameters": [
        {"name": "op", "type": "string", "description": "start|record|finish|report|list|clear (default report).", "required": False, "default": "report", "enum": ["start", "record", "finish", "report", "list", "clear"]},
        {"name": "run_id", "type": "string", "description": "Named run for start/record/finish/report/clear.", "required": False},
        {"name": "goal", "type": "string", "description": "Run goal text (op=start).", "required": False},
        {"name": "recipe", "type": "string", "description": "Recipe name the run follows (op=start).", "required": False},
        {"name": "step", "type": "string", "description": "Step id/label for op=record; re-recording the same step updates it (idempotent).", "required": False},
        {"name": "app_id", "type": "string", "description": "App executed at this step (op=record).", "required": False},
        {"name": "status", "type": "string", "description": "ok|fail|skip for op=record (default ok).", "required": False, "default": "ok", "enum": ["ok", "fail", "skip"]},
        {"name": "summary", "type": "string", "description": "Capped step result/error summary (op=record).", "required": False},
        {"name": "tab_ref", "type": "string", "description": "Optional tab label produced by the step (op=record).", "required": False},
        {"name": "outcome", "type": "string", "description": "ok|fail|partial for op=finish (default ok).", "required": False, "default": "ok", "enum": ["ok", "fail", "partial"]},
        {"name": "max_runs", "type": "integer", "description": "Max named runs retained (1-30).", "required": False, "default": 10},
        {"name": "max_steps", "type": "integer", "description": "Max steps per run (1-100).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "description": "Per summary/goal char cap (max 2000).", "required": False, "default": 400},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "run_id", "type": "string", "description": "Named run affected.", "required": False},
        {"name": "status", "type": "string", "description": "Run status: running|ok|fail|partial.", "required": False},
        {"name": "steps", "type": "list", "description": "Capped [{step, app_id, status, summary, tab_ref}] rows (report).", "required": False},
        {"name": "step_count", "type": "integer", "description": "Number of recorded steps.", "required": False},
        {"name": "ok_count", "type": "integer", "description": "Steps with status ok.", "required": False},
        {"name": "fail_count", "type": "integer", "description": "Steps with status fail.", "required": False},
        {"name": "skip_count", "type": "integer", "description": "Steps with status skip.", "required": False},
        {"name": "failures", "type": "list", "description": "Capped [{step, app_id, summary}] of failed steps.", "required": False},
        {"name": "report", "type": "string", "description": "Compact ordered trace text, capped and tab-readable (report).", "required": False},
        {"name": "runs", "type": "list", "description": "Capped [{run_id, goal, status, step_count}] overview (list).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when runs/steps/text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on invalid op/status, unknown run_id or missing run_id.", "required": False},
    ],
    "config_schema": [
        {"name": "max_runs", "type": "integer", "label": "Max Runs", "description": "Maximum named runs retained (1-30).", "required": False, "default": 10},
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Maximum steps per run (1-100).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per summary/goal char cap (max 2000).", "required": False, "default": 400},
    ],
}
```

## Handler plan (`handler.py`)
- Class `RunLogHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no I/O.
- **State:** canonical `runs` dict keyed by `agent_id`, each run holding
  `{goal, recipe, status, steps[]}` (the `task_board`/`claim_verdict`
  module-dict pattern); an explicit `steps`/`runs` param always wins so a human
  can seed/transplant state. Echo the active run to this app's own tab via
  `_update_tabs` under the same `_tab_label` so the trace survives the per-turn
  context rebuild. Harness keys are trusted/injected (issue #107); read caps
  via `ctx.get_app_config` with an in-action fallback.
- **Ops:** `start` creates a run (`status=running`, empty steps, reject duplicate
  id); `record` appends a capped step and updates an existing step with the same
  `step` id (idempotent retry safety for `loop_control`); `finish` sets
  `outcome`; `report` renders counts + ordered trace + `failures`; `list`
  renders a runs overview; `clear` removes a run. Unknown/missing `run_id` and
  invalid `status`/`outcome` → clean `success=False` errors. Cap
  goals/summaries at `max_chars`, runs at `max_runs`, steps at `max_steps`.
- **generate_interface:** `interface.build_interface` — header
  `[run_log] (label)`, `Run: <id>  Status: <status>  Steps: N (ok/fail/skip)`,
  capped numbered `1. [ok] <app_id> — <summary>` rows and a `Failed:` block via
  `output.truncate_lines` (~50 lines). Empty hint: `execute with {"op": "start",
  "run_id": "r1", "goal": "..."}`.
- **get_action_summary:** `run_log: <op> <run_id> -> <status>, steps=N fails=M`.
- **Safety:** deterministic, tab-state only, stdlib only; no file/shell/network
  I/O, no writes, no secrets, no execution; bounded runs/steps/chars. No new
  shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `run_log`.
2. `{"open_app": "run_log", "params": {}}` → READ header + "Not executed yet"
   hint.
3. `{"command": "execute", "app_id": "run_log", "action": {"op": "start", "run_id": "r1", "goal": "fix bug", "recipe": "search_read_edit_test"}}`
   → READ `Run: r1`, `Status: running`, `Steps: 0`.
4. `record` `{"run_id": "r1", "step": "1", "app_id": "fetch_url", "status": "ok", "summary": "fetched page"}` and
   `{"step": "2", "app_id": "patch_apply", "status": "fail", "summary": "stale hunk"}` → READ
   ordered trace with `[ok]`/`[fail]` glyphs, `Steps: 2 (1/1/0)` and a `Failed:`
   row for step 2.
5. Re-record step 2 with `status: "ok"` → READ step 2 updated in place, still
   two steps (idempotent).
6. `{"op": "finish", "run_id": "r1", "outcome": "partial"}` → READ
   `Status: partial`; `{"op": "report", "run_id": "r1"}` → READ the compact
   ordered trace + counts; `{"op": "list"}` → READ an overview row for `r1`.
7. `{"op": "record"}` with no `run_id`, an unknown id, or `status: "maybe"` →
   READ clean `success=False` errors; `max_steps=1` on a 2-step run → READ
   `truncated=True`.
8. `{"list_tabs": true}` → confirm `_update_tabs` kept a single run-log tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **media**
Rationale: it is the observability/audit layer of the compose stack, beside
`stage_digest` (current snapshot) and `workflow`/`recipe_book` (execution) —
tab-state only, stdlib, no new shared helper. Queue rank: **first in the media
queue** — media is fully built/idle and this closes the last blind spot in
composition: after a run agents and humans can finally see the ordered
step→status→summary story, so partial failures and loop retries stop vanishing
into `past_actions`.
