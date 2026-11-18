# Proposal: `plan_readiness` (media)

Status: accepted by gate (2026-11-18) — built by dept/media (commit 0156dc4) and merged to main by gate (2026-11-18, merge d9e74dc); live in `apps/plan_readiness/`, checked off in `BATCH-QUEUE.md` and listed in README (123 apps). media-check #7148 per-app CHECK PASS (overall 2/2 apps PASS, branch owned-only PASS; both new apps verified via standalone open→execute→READ harness; scheduler verifier recorded no verifier session — flagged as tooling noise); gate's post-merge `python3 tests/sim_observe.py` (exit 0, all manifests OK, 123-app catalog incl. plan_readiness; full session start / catalog / open→execute→close / write→read roundtrip / terminal echo / garbage feedback all observed) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)

The compose control plane can author, validate, order, rehearse, fan out and
recover a plan — but it cannot answer **"can this plan actually run right now?"**:

1. **Shape is checked, bindings are not.** `plan_validate` checks app allowlist
   and param shapes; `param_bridge` maps explicit values; `step_orderer` fixes
   order; `plan_dryrun` rehearses the shape. None verifies that every required
   input of every step is *bound* — a literal in `params`, an output produced by
   an earlier step, a named `handoff_card` card, or an already-available field —
   so a workflow launches with a missing `url`/`token` and fails mid-run, leaving
   partial staged tabs.
2. **Availability is spread across tabs.** `handoff_card` stores named values,
   `stage_digest` snapshots live tab results, `param_bridge` maps fields, but
   nothing correlates a step's declared `needs` with what is actually available
   at launch. The agent eyeballs N tabs per context rebuild to re-derive the
   same answer (VISION.md lens #3).
3. **Forward references are silent.** `step_orderer` can order by declared
   dependencies, but if a plan reaches `workflow` with step 1 needing a field
   only step 3 produces, the failure surfaces as a runtime blank — there is no
   "forward reference" warning or a deterministic ready/blocked verdict.
4. **No human-inspectable readiness table.** A person stepping into the simulator
   sees the plan and the tabs, but no per-step `bound / unbound / produced-by`
   rows — the human-drivability rule fails exactly at the pre-flight decision.

`plan_readiness` is a deterministic, offline **pre-flight input-readiness gate**
for composed plans. From a capped `steps_json` list
(`{label,app_id?,params?,needs?,required?,produces?}` — the `workflow` /
`plan_validate` shape, where `needs`/`required` are field names), `cards_json`
(`{name,value?}` — `handoff_card` shape), `available_json` (list of field names
 already in context — `stage_digest` shape) and an optional `snapshot` of named
plans, it resolves every required input of every step to a source (`literal`,
`produced:<label>`, `card:<name>`, `available`) or flags it `unbound`, and emits
capped per-step `rows` (`{step,label,ready,unbound,sources,reason}`), counts,
`ready`, `blocking_steps`, `forward_refs` (a need produced only by a later
step), a capped `resolved_params_json` map (label → params with card values
substituted), and ready-to-paste `handoff_card.capture` / `param_bridge` /
`plan_validate` / `workflow` / `task_board.add` params. `op=check` scores supplied
data; `set` / `run` / `list` / `clear` manage named plan snapshots in tab state.
Stdlib `json`/`re`/`collections`, offline, tab-state, no network/file/shell I/O,
no execution — it only reasons over supplied plans and emits params.

Distinct from `plan_validate` (step shape and app allowlist, not binding
availability), `param_bridge` (maps explicit params, no readiness verdict),
`handoff_card` (stores values, no plan correlation), `step_orderer` (orders a
list, no data availability), `plan_dryrun` (rehearses shape, not binding
resolution), `workflow` (executes), `effect_audit` (side effects),
`plan_policy_gate` (policy allow/deny), `run_report` (closeout) and
`goal_gate` (outcome scoring). No new shared helper.

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "plan_readiness",
    "name": "Plan Readiness",
    "description": (
        "Deterministic offline pre-flight input-readiness gate for composed "
        "plans: resolve every required step input to a literal, an earlier "
        "step's output, a named handoff_card card or an available field; flag "
        "unbound inputs and forward references; emit per-step rows, a ready "
        "verdict, resolved params and ready-to-paste handoff_card / "
        "param_bridge / plan_validate / workflow / task_board params. Stdlib, "
        "tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🚦",
    "parameters": [
        {"name": "op", "type": "string", "description": "check|set|run|list|clear (default check). check scores supplied data; set stores a named snapshot; run re-checks stored data.", "required": False, "default": "check", "enum": ["check", "set", "run", "list", "clear"]},
        {"name": "name", "type": "string", "description": "Snapshot name for set/run/list/clear (default 'default').", "required": False, "default": "default"},
        {"name": "steps_json", "type": "string", "description": "JSON list of {label,app_id?,params?,needs?,required?,produces?} (workflow/plan_validate shape). needs/required may also be {name,source?} maps.", "required": False, "default": "[]"},
        {"name": "cards_json", "type": "string", "description": "JSON list of {name,value?} named cards (handoff_card shape).", "required": False, "default": "[]"},
        {"name": "available_json", "type": "string", "description": "JSON list of field names already available in context (stage_digest shape).", "required": False, "default": "[]"},
        {"name": "require_produces", "type": "boolean", "description": "When true (default), a need produced only by a LATER step is blocking; when false it is a forward_ref warning only.", "required": False, "default": True},
        {"name": "snapshot", "type": "string", "description": "For set: JSON {name?,steps,cards?,available?,require_produces?} stored in tab state.", "required": False},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the snapshot registry; wins over tab state when supplied.", "required": False},
        {"name": "max_steps", "type": "integer", "description": "Max steps checked (1-40, default 16).", "required": False, "default": 16},
        {"name": "max_fields", "type": "integer", "description": "Max required fields resolved per step (1-40, default 20).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per field/reason/hint char cap (1-500, default 200).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (a blocked check is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Snapshot name used/affected.", "required": False},
        {"name": "step_count", "type": "integer", "description": "Steps checked after caps.", "required": False},
        {"name": "ready_count", "type": "integer", "description": "Steps with all required inputs bound.", "required": False},
        {"name": "blocked_count", "type": "integer", "description": "Steps with >=1 unbound required input.", "required": False},
        {"name": "unbound_count", "type": "integer", "description": "Total unbound required fields.", "required": False},
        {"name": "ready", "type": "boolean", "description": "True when >=1 step and no step is blocked.", "required": True},
        {"name": "rows", "type": "list", "description": "Capped [{step,label,ready,unbound:[field,...],sources:{field:source},reason}] rows.", "required": False},
        {"name": "blocking_steps", "type": "list", "description": "Capped [{step,label,unbound}] rows.", "required": False},
        {"name": "forward_refs", "type": "list", "description": "Capped [{step,field,produced_by}] rows (need produced only by a later step).", "required": False},
        {"name": "resolved_params_json", "type": "string", "description": "Capped JSON {label: {param: value}} with card values substituted into params.", "required": False},
        {"name": "card_hint", "type": "string", "description": "Ready-to-paste handoff_card.capture params for unbound fields.", "required": False},
        {"name": "bridge_hint", "type": "string", "description": "Ready-to-paste param_bridge source_json for resolved fields.", "required": False},
        {"name": "validate_hint", "type": "string", "description": "Ready-to-paste plan_validate params for the checked step list.", "required": False},
        {"name": "workflow_hint", "type": "string", "description": "Ready-to-paste workflow(recipe=custom) params when ready.", "required": False},
        {"name": "task_hint", "type": "string", "description": "Ready-to-paste task_board.add lines for unbound fields, one per line.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when steps/fields/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, empty steps, bad op/flags/caps.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that checked the plan (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped snapshot registry; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "require_produces", "type": "boolean", "label": "Require Produces", "description": "Forward references block when true (default).", "required": False, "default": True},
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Maximum steps checked (1-40).", "required": False, "default": 16},
        {"name": "max_fields", "type": "integer", "label": "Max Fields", "description": "Maximum required fields per step (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per field/reason/hint char cap (1-500).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)

- Class `PlanReadinessHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`/`collections`. No cross-app imports, no core edits, no
  file/shell/network I/O, no execution — it only reasons over supplied plans and
  emits params.
- **State:** named snapshots + last report live in this app's own tab via
  `_update_tabs` (tab-authoritative — no module global, no #115 instance);
  `state_json` is an explicit seed/transplant for self-tab read-back (the
  `replan` / `branch_merge` pattern). `op=set` stores a named snapshot, `run`
  re-checks it, `list` re-reads, `clear` resets. Harness keys trusted; caps/
  `require_produces` via `ctx.get_app_config` (`_app_config_from`) with in-action
  fallback.
- **Decode & normalize (deterministic):** `steps_json` / `cards_json` /
  `available_json` / `snapshot` / `state_json` accept a JSON string or an
  already-decoded list/dict. `needs` and `required` are merged into one ordered
  field-name list per step; a `{name,source?}` map wins over a bare string and
  its `source` (if given) is a preferred resolution hint. `produces` is a list
  of field names. All loops bounded by `max_steps` / `max_fields`.
- **Resolve each field (fixed precedence):** (1) a non-empty literal `params`
  key of the same name → `literal` (empty string / `None` counts as unbound,
  documented); (2) an `available_json` entry → `available`; (3) a named card
  → `card:<name>` with its value substituted into `resolved_params_json`;
  (4) a field produced by an **earlier** step → `produced:<label>`; (5) a field
  produced only by a **later** step → `forward_refs` row, blocking only when
  `require_produces=true`; (6) otherwise → `unbound`. A step is `ready` when it
  has no unbound field and no blocking forward ref.
- **Verdict & handoffs:** `ready = step_count>0 and blocked_count==0`;
  `blocking_steps` lists every non-ready step. `card_hint` is a
  `handoff_card.capture` payload for unbound fields, `bridge_hint` a
  `param_bridge.source_json` from resolved fields, `validate_hint` a
  `plan_validate` payload for the step list, `workflow_hint` a
  `workflow(recipe=custom)` payload emitted only when `ready`, and `task_hint`
  one `task_board.add` line per unbound field. A blocked check is a valid
  `success=True` observation (observe, don't assert); it never executes the plan.
- **generate_interface:** `interface.build_interface` — header
  `[plan_readiness] (label)`, line `Steps: <s>  Ready: <r>  Blocked: <b>
  Unbound: <u>  Forward: <f>  Ready: <bool>`, capped `<i>. <label> <ready|blocked>
  [unbound fields]` rows, capped `Forward:` / `Next:` lines via
  `output.truncate_lines` (~50 lines). Empty hint: `execute with
  {"steps_json":[{label,needs:[...],produces:[...]}]}`.
- **get_action_summary:** `plan_readiness: <op> -> steps=<s> blocked=<b> ready=<bool>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  network/file/shell I/O, no execution, no secrets; bounded steps/fields/rows/
  chars; never mutates or runs another app, never claims a field is bound when
  it is not. No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `plan_readiness`,
   `handoff_card`, `param_bridge`, `plan_validate`, `workflow`, `task_board`,
   `stage_digest`.
2. `{"open_app":"plan_readiness","params":{}}` → READ header + "provide
   steps_json" hint.
3. `check` a three-step plan: s1 `produces:["url"]`, s2 `needs:["url"]`,
   s3 `needs:["token"]` with no card/available/producer → READ `step_count=3`,
   `ready_count=2`, `blocked_count=1`, `unbound_count=1`, s3 `unbound=["token"]`,
   `blocking_steps` naming s3, `ready=false`, and a `card_hint` for `token`.
4. Capture a `token` card via `handoff_card.capture` from that hint, then re-run
   `check` with `cards_json=[{name:"token",value:"abc"}]` → READ s3 ready,
   `ready=true`, `resolved_params_json` containing `{"token":"abc"}` and a
   `workflow_hint`; paste it into `workflow` → READ accepted `recipe=custom`.
5. Reorder so s1 `needs:["url"]` and s2 `produces:["url"]` → READ a `forward_refs`
   row `{step:1,field:"url",produced_by:2}` and s1 blocked with `require_produces`
   default; flip `require_produces=false` → READ s1 no longer blocked and the
   forward ref kept as a warning only.
6. Give s2 `params:{"url":""}` (empty literal) → READ `url` unbound despite the
   key existing; fill it with a real literal → READ `sources.url="literal"`.
7. READ `bridge_hint`; paste into `param_bridge` → READ accepted. READ
   `validate_hint`; paste into `plan_validate` → READ accepted. READ
   `task_hint`; paste a line into `task_board.add` → READ the task appears.
8. Edge/error: malformed `steps_json`/`cards_json`/`available_json`, empty steps,
   bad `op`/flags/caps → each READ a clean `success=False`; `max_steps=1`,
   `max_fields=1`, `max_chars=6` → READ `truncated=true`.
9. `set` a named snapshot → READ stored; `run` → READ re-checked; `list` → READ
   it; `clear` → READ empty; `{"list_tabs":true}` → confirm a single
   plan_readiness tab; `{"close_tab":"<id>"}` → close it.

## Owning dept: **media**

Rationale: it is the missing *pre-flight readiness* step of the compose loop,
beside `plan_validate`, `param_bridge`, `handoff_card` and `workflow` — offline,
deterministic, tab-state, stdlib, no I/O, no execution, no new shared helper,
emits params only. Queue rank: **second in the media queue**, behind the pending
`run_report` line (readiness prevents a mid-run failure before execution;
`run_report` explains the run after it — complementary, and both remove a
per-turn, by-eye reconstruction, VISION.md lens #3). It does not overlap
`plan_validate` (shape/allowlist), `param_bridge` (explicit mapping),
`handoff_card` (store only), `step_orderer` (order, not availability),
`plan_dryrun` (shape rehearsal), `workflow` (executes), `effect_audit` (side
effects), `plan_policy_gate` (policy), `run_report` (closeout) or `goal_gate`
(outcome). Proposed by ideate 2026-11-18.
