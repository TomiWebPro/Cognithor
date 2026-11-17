# Proposal: `loop_control` (media)

Status: accepted by gate (2026-11-17) — ranked third in `queues/media.md`
(after the pending `handoff_card` and `branch_gate`); pending build.
See `proposals/README.md`.

## Purpose (the weakness)
The composition stack now has planning (`task_board`), step lists
(`recipe_book`), linear fan-out (`workflow`), collection (`stage_digest`),
row-set merge (`data_join`), value passing (`handoff_card`, pending) and if/else
routing (`branch_gate`, pending). What it still lacks is the third basic control
flow: **iteration**. Every composed pipeline is linear or one-shot; agents:

1. **Unroll loops by hand** — "retry `fetch_url` up to 3 times until `ok` is
   true, then give up" is re-decided in the agent's own turn by re-reading tab
   results, so the retry count and stop decision drift between turns.
2. **Have no bounded iteration state** — context is rebuilt every turn and
   past-actions keeps only a truncated outcome, so a recipe cannot remember
   "this is attempt 2 of 3" or carry an iteration-varying parameter forward.
3. **Cannot express stop conditions** — `branch_gate` chooses once; there is no
   primitive that tests a condition per pass, advances a counter, and emits the
   next step's params until a limit or a stop signal is reached.

`loop_control` is a per-agent, tab-state **for/while primitive**: define a named
loop with a target `{app_id, params}`, a `max_iterations` bound and optional
stop conditions over named fields (the same `eq/ne/contains/gt/lt/exists`
vocabulary as `branch_gate`). `start` seeds it; `step` evaluates a context
(explicit, or merged from a `handoff_card` card / allowlisted live-tab fields),
and either emits `done=true` (condition met or bound exhausted) or the next
iteration's `{app_id, params}` as a ready-to-paste `next_params` sketch with the
current `iteration` bound into params. It is distinct from `branch_gate`
(single decision, no counter) and `workflow` (fixed fan-out, no stop test).
Tab-state only, read-only on other tabs, bounded, fully human-observable in the
simulator.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "loop_control",
    "name": "Loop Control",
    "description": (
        "Per-agent tab-state for/while primitive: define a named loop (target "
        "app + params, max_iterations, stop conditions); step a context and emit "
        "either done=true or the next iteration's app_id/params as ready-to-paste "
        "params. No filesystem/network I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔁",
    "parameters": [
        {"name": "op", "type": "string", "description": "start|step|list|get|clear (default step).", "required": False, "default": "step", "enum": ["start", "step", "list", "get", "clear"]},
        {"name": "name", "type": "string", "description": "Loop name for start/step/get/clear.", "required": False},
        {"name": "app_id", "type": "string", "description": "Target app_id to run each iteration (op=start).", "required": False},
        {"name": "params", "type": "object", "description": "Base params for the target app; iteration field is added per pass (op=start).", "required": False},
        {"name": "iteration_field", "type": "string", "description": "Param name into which the 1-based iteration is written (default 'iteration').", "required": False, "default": "iteration"},
        {"name": "max_iterations", "type": "integer", "description": "Hard cap on passes (1-20).", "required": False, "default": 3},
        {"name": "stop_conditions", "type": "list", "description": "For start: [{field, op, value}] (op eq|ne|contains|gt|lt|exists); all must hold to stop.", "required": False},
        {"name": "context", "type": "object", "description": "For step: {field: value} explicit context (primary offline path).", "required": False},
        {"name": "card", "type": "string", "description": "For step: handoff_card card name merged into context (optional).", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent whose tabs are read for optional live-tab fields.", "required": False},
        {"name": "tab_label", "type": "string", "description": "Open tab label to read allowlisted fields from (live path).", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Loop name.", "required": False},
        {"name": "loops", "type": "list", "description": "Capped [{name, app_id, iteration, max_iterations}] rows (op=list).", "required": False},
        {"name": "iteration", "type": "integer", "description": "Current/last pass number (1-based).", "required": False},
        {"name": "max_iterations", "type": "integer", "description": "Configured pass cap.", "required": False},
        {"name": "done", "type": "boolean", "description": "True when stop conditions matched or the cap was hit.", "required": True},
        {"name": "reason", "type": "string", "description": "stop_condition | max_iterations | continue.", "required": False},
        {"name": "next_params", "type": "string", "description": "Capped JSON {app_id, params} for the next pass, or empty when done (op=step).", "required": False},
        {"name": "error", "type": "string", "description": "Error on invalid op, unknown name, bad condition or missing context.", "required": False},
    ],
    "config_schema": [
        {"name": "max_iterations", "type": "integer", "label": "Max Iterations", "description": "Hard pass cap (1-20).", "required": False, "default": 3},
        {"name": "max_loops", "type": "integer", "label": "Max Loops", "description": "Maximum named loops kept (1-12).", "required": False, "default": 6},
        {"name": "max_chars", "type": "integer", "label": "Max Field Chars", "description": "Per field-value char cap (max 1000).", "required": False, "default": 300},
    ],
}
```

## Handler plan (`handler.py`)
- Class `LoopControlHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no I/O.
- **State:** named loops are stored in `params` as
  `{name: {app_id, params, iteration_field, max_iterations, stop_conditions, iteration, done}}`;
  after each mutating op the handler returns `_update_tabs` rewriting this app's
  own tab params with the new state under the same `_tab_label` (the
  `task_board`/`handoff_card`/`branch_gate` pattern), so the counter and stop
  state survive the per-turn context rebuild. Per-agent, per-tab — no shared
  mutable state.
- **start:** validate `name`, `app_id`, `params`, `max_iterations` (1-20),
  `iteration_field`, and `stop_conditions` (`[{field, op, value}]`, `op` in the
  fixed enum); enforce `max_loops`; reject empty/invalid input with a clean
  error. Initialise `iteration=0`, `done=false`; unknown condition op → clean
  error (never silently treat as true).
- **step:** require an existing, not-done loop and a context — explicit
  `context` (primary offline path), optionally merged with a `handoff_card`
  card's allowlisted fields (`card`) and/or allowlisted live-tab fields via the
  accepted `apps/_lib/tabs.py::list_open_tabs(agent_id)` helper when landed, with
  the `stage_digest` duck-typed fallback today. Cap values via
  `output.truncate_text(max_chars)`. Evaluate stop conditions with the same
  operators as `branch_gate`; all must hold to stop.
  - **Stop path:** if any stop condition holds → `done=true, reason="stop_condition"`;
    if `iteration >= max_iterations` → `done=true, reason="max_iterations"`.
    `next_params=""`.
  - **Continue path:** increment `iteration`, build params =
    `base params + {iteration_field: iteration}`, emit capped JSON
    `{"app_id": ..., "params": ...}` as `next_params`, `done=false,
    reason="continue"`. A final pass that reaches the cap still emits its
    params but marks the stored loop `done` so the *next* step reports exhausted.
  - Empty context with no card/tab → clean `success=False` error.
- **list / get / clear:** inspect or remove named loops; unknown name → clean
  error.
- **generate_interface:** `interface.build_interface` — header
  `[loop_control] (label)`, `Loop: <name>  <iteration>/<max_iterations>`, a
  `Last: done=<bool> reason=<reason>` line, a `Next: <app_id>` line and the
  capped `next_params` JSON, then capped loop rows via `output.truncate_lines`
  (~20 lines). Empty hint: `execute with {"op": "start", "name": "retry",
  "app_id": "fetch_url", "max_iterations": 3}`.
- **get_action_summary:** `loop_control: <op> -> <name> <i>/<n> done=<bool>`.
- **Safety:** deterministic, tab-state only; the card/live path is read-only on
  other tabs; no writes to files, no shell, no network, no secrets; bounded
  loops/iterations/values. Relies on the already-accepted `_lib/tabs.py` request
  in `proposals/_lib-requests.md` (gate owns `_lib/`); no *new* shared helper.

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `loop_control`.
2. `{"open_app": "loop_control", "params": {}}` → READ header + "Not executed
   yet" hint.
3. `{"command": "execute", "app_id": "loop_control", "action": {"op": "start", "name": "retry", "app_id": "fetch_url", "params": {"url": "https://example.com"}, "max_iterations": 3, "stop_conditions": [{"field": "ok", "op": "eq", "value": true}]}}`
   → READ `Loop: retry 0/3`, one loop row.
4. `{"op": "step", "name": "retry", "context": {"ok": false}}` → READ
   `iteration=1`, `done=false`, `reason=continue`, and a `next_params` JSON
   `{"app_id": "fetch_url", "params": {"url": "...", "iteration": 1}}`.
5. `{"op": "step", "name": "retry", "context": {"ok": false}}` → READ
   `iteration=2`, still not done.
6. `{"op": "step", "name": "retry", "context": {"ok": true}}` → READ
   `done=true`, `reason=stop_condition`, `next_params` empty.
7. Exhaustion path: start `max_iterations=2` with no stop conditions, step twice
   with `{"ok": false}` → READ the second pass emits params but the loop is
   exhausted; a further `step` → READ `done=true`, `reason=max_iterations`.
8. Card path: run `handoff_card` to capture `{"ok": true}`, then
   `{"op": "step", "name": "retry2", "card": "res1"}` → READ the stop branch from
   the card (offline `context` remains the fallback).
9. `{"op": "step"}` with no context → READ clean `success=False`; a `start` with
   an invalid condition op → READ clean error; `{"op": "get", "name": "nope"}`
   → READ clean error; `{"op": "clear"}` → READ empty.
10. `{"list_tabs": true}` → confirm `_update_tabs` kept a single loop tab;
    `{"close_tab": "<id>"}` → close loop.

## Owning dept: **media**
Rationale: it is composition control-flow beside media's `workflow`,
`recipe_book`, `handoff_card` and `branch_gate` — the missing for/while primitive
that lets recipes retry/iterate on the data actually produced. Tab-state only,
read-only on other tabs, no core edits, no new shared helper. Queue rank:
**third in the media queue**, directly behind the pending `handoff_card`
(named values) and `branch_gate` (if/else) — those two plus this one complete the
compose loop's control surface (bind → route → repeat) without any I/O or core
change.
