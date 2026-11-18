# Proposal: `run_checkpoint` (media)

Status: accepted by gate (2026-11-17) — built by dept/media (commit 8900e81) and merged to main by gate (2026-11-18, merge 38225b1); live in `apps/run_checkpoint/`, checked off in `BATCH-QUEUE.md` and listed in README. Gate's post-merge `tests/sim_observe.py` (exit 0, all 41 checked manifests OK, 95-catalog app incl. run_checkpoint) plus an independent manifest/handler contract check (dir==app_id, AppHandler present, py_compile OK) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)
Composed runs have a rich control plane: `workflow` / `recipe_book` fan out
staged tabs, `loop_control` / `branch_gate` drive control flow, `handoff_card`
carries named values, and the pending `run_log` / `run_budget` /
`failure_recovery` / `context_audit` make runs observable, governable,
recoverable and cheap. What is missing is a **resume point**:

1. **An interrupted run restarts from step 1.** Context is rebuilt every turn;
   if a run is paused (budget cap, a failure decision, or simply a new turn),
   nothing records *which steps already completed*. The agent re-fetches,
   re-reads and re-spends budget on work it already did (VISION.md lens #3 —
   every wasted token is paid on EVERY turn).
2. **Observability ≠ resumability.** `stage_digest` reports *what happened* in
   open tabs and `run_log` records events, but neither answers "where do I
   pick up?". `failure_recovery` decides what to do about *one* failed step; it
   does not persist a run-level checkpoint across turns. `handoff_card` stores
   values but not the completed-step set or the next step.
3. **Cannot see resume state in the simulator.** A human stepping into a
   long run sees staged tabs but no compact "3 of 7 steps done, next = X" view
   and no ready-to-paste params for the next step.

`run_checkpoint` is a per-agent tab-state **checkpoint/resume ledger**: `save`
a named run (recipe/step list, completed step ids, optional handoff cards),
`list` / `get` saved runs, and `resume` — diff the saved completed set against
the current step list and emit the first uncompleted step as a ready-to-paste
`{app_id, params}` sketch plus a done flag. Tab-state only, stdlib, no I/O,
fully human-observable. Distinct from `run_log` (event record),
`failure_recovery` (single-step retry policy) and `handoff_card` (value store).
No new shared helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "run_checkpoint",
    "name": "Run Checkpoint",
    "description": (
        "Per-agent tab-state checkpoint/resume ledger for composed runs: save "
        "named runs (step list + completed ids + optional handoff cards), "
        "list/get them, and resume by emitting the first uncompleted step as "
        "ready-to-paste params. Offline, stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔖",
    "parameters": [
        {"name": "op", "type": "string", "description": "save|list|get|resume|clear (default resume).", "required": False, "default": "resume", "enum": ["save", "list", "get", "resume", "clear"]},
        {"name": "run_id", "type": "string", "description": "Named run (default 'default').", "required": False, "default": "default"},
        {"name": "steps_json", "type": "string", "description": "JSON array of step ids or {app_id, params?, tab_label?} for the full run.", "required": False},
        {"name": "completed_json", "type": "string", "description": "JSON array of completed step ids/indices (save).", "required": False},
        {"name": "cards_json", "type": "string", "description": "Optional JSON object of named cards to persist with the run (save).", "required": False},
        {"name": "agent_id", "type": "string", "description": "State owner (trusted harness id injected by the runner).", "required": False, "default": ""},
        {"name": "runs_state", "type": "string", "description": "Optional JSON state seed; when given, overrides tab state (human transplant).", "required": False},
        {"name": "max_runs", "type": "integer", "description": "Max named runs retained (1-30).", "required": False, "default": 12},
        {"name": "max_steps", "type": "integer", "description": "Max steps per run (1-100).", "required": False, "default": 60},
        {"name": "max_chars", "type": "integer", "description": "Per step/label char cap (max 1000).", "required": False, "default": 300},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op applied (a done/empty run is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "run_id", "type": "string", "description": "Named run affected.", "required": False},
        {"name": "runs", "type": "list", "description": "Capped [{run_id, total, done, remaining, updated_turn}] overview (list).", "required": False},
        {"name": "total_steps", "type": "integer", "description": "Steps in the current/saved run.", "required": False},
        {"name": "done_steps", "type": "integer", "description": "Steps marked completed.", "required": False},
        {"name": "remaining_steps", "type": "integer", "description": "Steps not yet completed (0 = done).", "required": False},
        {"name": "completed", "type": "list", "description": "Capped completed step ids.", "required": False},
        {"name": "next_step", "type": "string", "description": "First uncompleted step sketch ({app_id, params}) or empty when done.", "required": False},
        {"name": "resume_hint", "type": "string", "description": "Ready-to-paste open_app params for next_step, or a done note.", "required": False},
        {"name": "cards", "type": "string", "description": "Persisted cards_json for the run (get/resume).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when runs/steps/cards were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on malformed JSON, unknown run or invalid op.", "required": False},
    ],
    "config_schema": [
        {"name": "max_runs", "type": "integer", "label": "Max Runs", "description": "Maximum named runs retained (1-30).", "required": False, "default": 12},
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Maximum steps per run (1-100).", "required": False, "default": 60},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per step/label char cap (max 1000).", "required": False, "default": 300},
    ],
}
```

## Handler plan (`handler.py`)
- Class `RunCheckpointHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`);
  stdlib `json`/`re`. No cross-app imports, no core edits, no I/O, no shell,
  no network, no writes.
- **State:** canonical `runs` dict keyed by `agent_id` then `run_id`, echoed
  into this app's own tab via `_update_tabs` under the same `_tab_label` so it
  survives the per-turn context rebuild (the `handoff_card` / `task_board`
  tab-authoritative pattern — no new #115 global). An explicit `runs_state`
  JSON param always wins so a human can seed/transplant state. Harness keys
  trusted/injected (#107); caps via `ctx.get_app_config` with an in-action
  fallback. Each run stores `{steps, completed, cards, updated_turn}`.
- **Ops:**
  - `save` — parse `steps_json` (list) and `completed_json` (list; entries may
    be step ids or indices); validate completed ⊆ steps, cap `max_steps`,
    parse optional `cards_json` object, store under `run_id`, cap `max_runs`.
  - `list` — capped `[{run_id, total, done, remaining, updated_turn}]` rows.
  - `get` — one run's detail, incl. `completed` and `cards`.
  - `resume` — use `steps_json` if given (the current recipe) else the saved
    step list; `remaining = [s for s in steps if s not in completed]`;
    `next_step` = first remaining step; `resume_hint` = ready-to-paste
    `{"open_app": "<app_id>", "params": <step.params or {}>}` sketch (or a
    "run complete" note when `remaining` is empty). A done run is
    `success=True`. Unknown `run_id` → clean error.
  - `clear` — remove one run (`run_id`) or all when `run_id` empty.
  - Malformed JSON / invalid op → clean `success=False` error.
- **generate_interface:** `interface.build_interface` — header
  `[run_checkpoint] (label)`, `Run: <id>  Steps: T  Done: D  Remaining: R`, a
  capped `completed`/`remaining` line and a `Next: <resume_hint>` hint via
  `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"op": "save", "run_id": "r1", "steps_json": "[{\"app_id\":\"web_search\"},{\"app_id\":\"fetch_url\"}]", "completed_json": "[\"web_search\"]"}` then `{"op": "resume", "run_id": "r1"}`.
- **get_action_summary:** `run_checkpoint: <run_id> steps=T done=D remaining=R`.
- **Safety:** deterministic, read-only, stdlib only; no I/O/writes/execution/
  network, no secrets; bounded runs/steps/chars. Never mutates a tab other
  than its own. No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `run_checkpoint`.
2. `{"open_app": "run_checkpoint", "params": {}}` → READ header + "Not executed
   yet" hint.
3. `save` with `run_id="r1"`, four steps (`web_search`, `fetch_url`,
   `claim_extract`, `answer_draft`) and `completed_json` naming the first two →
   READ stored state `Steps: 4  Done: 2  Remaining: 2`.
4. `resume` `r1` → READ `next_step` = `claim_extract` and a ready-to-paste
   `{"open_app": "claim_extract", "params": {}}` `resume_hint`.
5. `save` a second run `r2`, then `list` → READ two capped run rows with
   done/remaining counts.
6. `get` `r1` with `cards_json` saved → READ the persisted `cards` object.
7. `save` `r1` again with all four completed, `resume` → READ `Remaining: 0`,
   a "run complete" note and `success=True`.
8. `{"steps_json": "not json"}`, `{"op": "resume", "run_id": "missing"}` and
   an invalid `op` → READ clean `success=False` errors; completed entry not in
   steps → READ a validation error.
9. `{"max_runs": 1}` / `{"max_steps": 1}` caps → READ `truncated=True`;
   `{"op": "clear", "run_id": "r1"}` → `list` READ without `r1`.
10. `{"list_tabs": true}` → confirm `_update_tabs` kept a single checkpoint tab;
    `{"close_tab": "<id>"}` → close loop.

## Owning dept: **media**
Rationale: it is the resume primitive of the compose stack, beside `workflow`
(fan-out), `stage_digest` (collect) and the pending `run_log` / `run_budget` /
`failure_recovery` / `context_audit` (observe / govern / recover / prune) —
tab-state, stdlib, no I/O, no new shared helper, and it stops an interrupted
run re-doing completed work. Queue rank: **fifth in the media queue**, behind
the pending `run_log` (first), `run_budget` (second), `failure_recovery` (third)
and `context_audit` (fourth): those make a run observable, governable,
recoverable and hygienic first; this persists the resume point so long or
interrupted runs pick up where they stopped. Distinct from `run_log` (what
happened) and `failure_recovery` (how to handle one failed step).
