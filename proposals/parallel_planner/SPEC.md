# Proposal: `parallel_planner` (media)

Status: accepted by gate (2026-11-18) — built by dept/media (commit c41a1e8; media-check #6717 agent PASS — scheduler verifier template bug per gate precedent) and merged to main by gate (2026-11-18, merge 97075ba); live in `apps/parallel_planner/`, checked off in `BATCH-QUEUE.md` and listed in README. See `proposals/README.md`.

## Purpose (the weakness)
The compose control plane can select apps (`capability_match`), order a step list
(`step_orderer`), validate it (`plan_validate`), rehearse its data flow
(`plan_dryrun`), bind and gate each step (`param_bridge`/`step_check`), and govern
the run (`run_log`/`run_budget`/`failure_recovery`/`goal_gate`) — but the actual
fan-out in `workflow` is still **hand-written**:

1. **No app decides what can run in parallel.** `step_orderer` computes
   producer→consumer edges and returns a *total order* (correct for sequencing,
   but it serializes independent work); `workflow` executes the steps the agent
   lists. With no dependency *levels*, the agent either runs everything serially
   — wasting budget and wall-clock — or guesses parallel groups and creates
   races where a consumer reads a tab before its producer fills it (the step-4
   "partial staged tabs" failure the whole compose stack exists to prevent).
2. **Write–write hazards are invisible.** Two steps that produce the same field
   may be fanned out together, so the later result silently overwrites the
   earlier one and `stage_digest` collects whichever landed last.
3. **The dependency graph is re-derived every turn.** Nothing persists the
   waves, so the agent re-reads every step's `{{label.field}}` tokens on each
   context rebuild (VISION.md lens #3).

`parallel_planner` is a deterministic, read-only **dependency-wave planner** for
composed runs: from a capped step list (`{label, app_id?, params?, produces?,
consumes?}` — the `step_orderer`/`plan_dryrun` convention) plus an optional
top-level `produces` map, it extracts `{{label.field}}` consumption tokens from
`params`/`consumes`, builds producer→consumer edges, detects cycles and
write–write conflicts, assigns each step a Kahn-style dependency **level**, and
emits `waves` — capped groups of labels that can fan out together — with a
`serialized` list for conflicting steps, `unresolved` tokens, `cycles`,
`sequential_steps`/`wave_steps`/`saved_slots`, a `ready` flag, a ready-to-paste
`workflow` fan-out param per wave and a `stage_digest` collect hint. Stdlib
`json`/`re`/`collections`, tab-state, no I/O, fully human-observable in the
simulator.

Distinct from `step_orderer` (a single valid order, no parallel waves or
hazards), `plan_dryrun` (rehearses a given order's data flow), `plan_validate`
(static token shape), `workflow` (executes hand-written steps) and
`stage_digest` (collects finished tabs). No new shared helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "parallel_planner",
    "name": "Parallel Planner",
    "description": (
        "Read-only dependency-wave planner for composed runs: extract "
        "{{label.field}} consumption tokens from a step list, build "
        "producer->consumer edges, detect cycles and write-write conflicts, "
        "assign Kahn dependency levels and emit parallel-safe workflow fan-out "
        "waves, a serialized list, unresolved tokens, counts, a ready flag and "
        "ready-to-paste workflow + stage_digest params. No execution, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧵",
    "parameters": [
        {"name": "op", "type": "string", "description": "plan|clear (default plan).", "required": False, "default": "plan", "enum": ["plan", "clear"]},
        {"name": "steps", "type": "list", "description": "[{label, app_id?, params?, produces? (list of fields), consumes? (list of 'label.field')}]. A JSON string is also accepted.", "required": False},
        {"name": "produces", "type": "object", "description": "Optional top-level {label: [field]} map for steps that omit per-step produces. A JSON string is also accepted.", "required": False},
        {"name": "max_steps", "type": "integer", "description": "Max steps consumed (1-60).", "required": False, "default": 30},
        {"name": "max_waves", "type": "integer", "description": "Max waves emitted (1-60).", "required": False, "default": 30},
        {"name": "max_rows", "type": "integer", "description": "Max wave/step/unresolved rows (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per label/token/sketch char cap (1-500).", "required": False, "default": 240},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a step list was parsed and a plan emitted (a cycle/unresolved result is a valid finding).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "step_count", "type": "integer", "description": "Steps consumed.", "required": False},
        {"name": "wave_count", "type": "integer", "description": "Parallel waves emitted.", "required": False},
        {"name": "sequential_steps", "type": "integer", "description": "Number of steps (the serial baseline).", "required": False},
        {"name": "wave_steps", "type": "integer", "description": "Steps actually scheduled in waves.", "required": False},
        {"name": "saved_slots", "type": "integer", "description": "sequential_steps - wave_count (throughput saved).", "required": False},
        {"name": "ready", "type": "boolean", "description": "True when no cycles, no unresolved tokens and no write-write conflicts.", "required": True},
        {"name": "waves", "type": "list", "description": "Capped [{wave, labels, reason}] groups safe to fan out together.", "required": False},
        {"name": "serialized", "type": "list", "description": "Capped labels forced serial due to a write-write conflict.", "required": False},
        {"name": "unresolved", "type": "list", "description": "Capped {{label.field}} tokens with no matching producer.", "required": False},
        {"name": "cycles", "type": "list", "description": "Capped label cycles detected in the dependency graph.", "required": False},
        {"name": "workflow_params", "type": "string", "description": "Capped ready-to-paste workflow fan-out params for wave 1 (or a 'resolve cycle/unresolved first' hint).", "required": False},
        {"name": "digest_params", "type": "string", "description": "Capped ready-to-paste stage_digest.collect params for the wave labels.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when steps/waves/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/malformed steps, duplicate labels, invalid op or bad caps.", "required": False},
    ],
    "config_schema": [
        {"name": "max_waves", "type": "integer", "label": "Max Waves", "description": "Maximum waves emitted (1-60).", "required": False, "default": 30},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum wave/step rows (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per label/token char cap (1-500).", "required": False, "default": 240},
    ],
}
```

## Handler plan (`handler.py`)
- Class `ParallelPlannerHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no I/O, no network, no writes, no step
  execution.
- **Input:** decode `steps` / `produces` from JSON strings or native objects; cap
  each. Every step needs a non-empty unique `label` (duplicate label → clean
  error); `app_id`, `params`, `produces`, `consumes` optional. `op=clear` resets;
  empty steps at plan is a clean error. Invalid op/caps → clean `success=False`.
- **Token extraction:** for each step, gather `{{label.field}}` regex tokens from
  a capped JSON dump of `params` and from `consumes` strings; normalize to
  `(label, field)`. Producer fields come from per-step `produces` or the
  top-level `produces` map; a step with no declared produces cannot be a
  producer. A token whose label is absent or whose field is not produced is a
  capped `unresolved` row (not an error).
- **Graph + levels:** add edge producer→consumer for each resolved token. Detect
  cycles with a bounded DFS; a cycle makes `ready=false` and emits capped
  `cycles` (the acyclic part is still planned). Assign each node
  `level = 0 if no deps else 1 + max(level(dep))` via Kahn-style relaxation in
  input order (stable tie-break). Group nodes by level into waves; within a wave,
  two steps that produce the same `(label, field)` are a write–write conflict —
  the later one moves to `serialized` and gains a dependency on the earlier one,
  which may push it into a later wave (recompute levels once after conflicts).
- **Output shaping:** `waves` are capped `[{wave, labels, reason}]` (reason names
  the shared dependency level); `serialized`/`unresolved`/`cycles` capped;
  `sequential_steps = step_count`, `wave_steps = number scheduled`,
  `saved_slots = step_count - wave_count`. `ready = no cycles and no unresolved
  and no serialized`. `workflow_params` is a capped ready-to-paste fan-out sketch
  for wave 1 (or a "resolve first" hint when not ready); `digest_params` a capped
  `stage_digest.collect` sketch for the wave labels. All strings/lists capped;
  `truncated` set when any cap bites. A cyclic/unresolved plan is `success=True`.
- **State / echo:** last result echoed into this app's own tab via `_update_tabs`
  under the same `_tab_label` (the `step_orderer`/`plan_dryrun` pattern); harness
  keys trusted (#107); caps via `ctx.get_app_config` with in-action fallback.
- **generate_interface:** `interface.build_interface` — header
  `[parallel_planner] (label)`, `Steps: <n>  Waves: <n>  Saved: <n>  Ready: <bool>`,
  capped `wave <n>: <labels>` rows and capped `Unresolved/Cycles/Serialized` and
  `Next:` lines via `output.truncate_lines` (~50 lines). Empty hint:
  `{"steps":[{"label":"s1","app_id":"fetch_url"},{"label":"s2","app_id":"html_to_text","params":{"text":"{{s1.text}}"}}]}`.
- **get_action_summary:** `parallel_planner: ready=<bool> waves=N saved=M steps=N`.
- **Safety:** deterministic, read-only, stdlib only; no files/shell/network I/O,
  no writes, no step execution, no secrets; bounded steps/waves/rows/chars; never
  mutates another tab. No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `parallel_planner`.
2. `{"open_app":"parallel_planner","params":{}}` → READ header + "Not executed yet" hint.
3. Two independent steps (`fetch_url` s1, `web_search` s2, no tokens) → READ
   `Steps: 2  Waves: 1  Saved: 1  Ready: yes`, one wave with both labels and a
   ready-to-paste `workflow_params`.
4. A chain s1 → s2 (`params.text = "{{s1.text}}"`) → READ two waves (s1 then s2),
   `Saved: 0`, `Ready: yes`, a `digest_params` hint for both labels.
5. A diamond s1 → s2, s1 → s3, s2+s3 → s4 → READ three waves (s1 / s2+s3 / s4),
   `Saved: 2`, s2 and s3 in the same wave.
6. Two steps producing the same field (`produces:["answer"]`) with no edge →
   READ `serialized` listing the later label, `Ready: no`, and a "resolve first"
   `workflow_params`.
7. A token `{{ghost.field}}` with no producer → READ `unresolved`, `Ready: no`;
   a cycle s1→s2→s1 → READ `cycles`, `Ready: no` (still a `success=True` plan).
8. Per-step `produces` vs top-level `produces` map → READ the same waves both
   ways; a step that declares no produces used as a token source → READ `unresolved`.
9. Empty steps, duplicate labels, malformed JSON, `{"op":"nope"}` → READ clean
   `success=False` errors; `{"max_waves":1,"max_chars":5}` → READ `truncated=true`;
   `{"op":"clear"}` → READ header reset.
10. `{"list_tabs":true}` → confirm a single planner tab; `{"close_tab":"<id>"}` →
    close loop.

## Owning dept: **media**
Rationale: it is the missing *parallelism* layer of the compose control surface,
beside `capability_match` (select), `step_orderer` (order) and `plan_dryrun`
(rehearse): `step_orderer` returns a total order and `workflow` fans out only what
the agent hand-writes, so independent work is serialized and guessed fan-out risks
races and write–write clobbers that `stage_digest` then collects. Stdlib,
tab-state, no I/O, no new shared helper. Queue rank: **second in the media queue
— directly behind the pending `step_orderer` (first)**, whose producer→consumer
token convention it consumes: media already carries a deep compose-governance
backlog, so this cheap planner is placed next to the ordering gate it extends,
ahead of the data-shape and verification apps (`data_profile`, `step_check`,
`contract_diff`, …) that assume a valid step list already exists. Distinct from
all existing media apps — none computes parallel execution waves.
