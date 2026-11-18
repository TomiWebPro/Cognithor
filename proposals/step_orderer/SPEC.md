# Proposal: `step_orderer` (media)

Status: accepted by gate (2026-11-18) — built by dept/media (commit 6ee579b, run 72) and merged to main by gate (2026-11-18, merge 97075ba); live in `apps/step_orderer/`, checked off in `BATCH-QUEUE.md` and listed in README. media-check #6735 saw a NO-OP (branch already merged by gate); the gate's post-merge `tests/sim_observe.py` (exit 0, all manifests OK, 87 catalog apps) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)
"Composing existing apps" is where agents are weakest, and the compose stack
still assumes the agent already put the steps in the right order:

1. **`plan_validate` only flags, it never fixes.** A step that consumes
   `{{s2.rows}}` before step `s2` runs is reported as an "unbound reference",
   and the agent must work out the correct order by hand. With 60+ apps and a
   context rebuilt every turn, that order is re-derived (and re-broken) on each
   attempt.
2. **`recipe_book` stores a linear list and `workflow` executes it as given.**
   Both trust the hand-written order, so a forward reference fails at step 4,
   leaving the exact partial staged tabs the whole stack exists to prevent.
3. **`plan_dryrun` rehearses a given order, it cannot produce one.** It tells
   you *where* the chain breaks, not what order would avoid the break.
4. **No topological view.** Nothing maps "which step produces which field" to
   "which step must therefore come first", so a valid permutation is missed and
   the agent either abandons the plan or burns fetch/tool budget on trial and
   error.

`step_orderer` is a read-only, deterministic **dependency-ordering gate** for
composed runs: given a step list (the `{app_id, tab_label?, params?}` shape from
`recipe_book.export` / `plan_validate`) plus a declared produces map (either a
`produces` object keyed by `tab_label`, or a per-step `_produces` field list), it
extracts `{{label.field}}` consumption tokens from each step's params, builds
producer→consumer edges, topologically sorts the steps with a stable tie-break
that preserves the original order where no dependency forces a change, and emits
`ordered_steps` ready to paste into `plan_validate`/`workflow`, a `moves` list
with reasons, `unresolved` tokens, `cycles`, and a `ready` flag. It computes an
order; it never runs a step. Stdlib `json`/`re`/`heapq`, tab-state, no I/O, no new
shared helper, fully human-observable in the simulator.

Distinct from `plan_validate` (checks a given order, no reordering),
`plan_dryrun` (rehearses a given order with samples), `recipe_book` (storage),
`workflow` (execution), and `param_bridge`/`handoff_card` (bind values within an
already-fixed order).

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "step_orderer",
    "name": "Step Orderer",
    "description": (
        "Read-only dependency-ordering gate for composed runs: from a step list "
        "and a declared produces map, extract {{label.field}} consumption tokens, "
        "build producer->consumer edges, topologically sort with a stable "
        "tie-break, and emit ordered_steps ready for plan_validate/workflow plus "
        "moves with reasons, unresolved tokens, cycles and a ready flag. No I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔀",
    "parameters": [
        {"name": "op", "type": "string", "description": "order|clear (default order).", "required": False, "default": "order", "enum": ["order", "clear"]},
        {"name": "steps", "type": "list", "description": "Step list [{app_id, tab_label?, params?, _produces?}] from recipe_book.export/plan_validate. A JSON string is also accepted.", "required": False},
        {"name": "produces", "type": "object", "description": "Optional {tab_label: [field, ...]} map of fields each step produces; 'fleet' wildcard means any field. Per-step _produces also accepted. A JSON string is also accepted.", "required": False},
        {"name": "seed_fields", "type": "list", "description": "Fields available before step 1 (e.g. handoff_card names); tokens naming these are never 'unresolved'.", "required": False},
        {"name": "stable", "type": "boolean", "description": "Preserve original order when no dependency forces a move (default true).", "required": False, "default": True},
        {"name": "max_steps", "type": "integer", "description": "Max steps consumed (1-50).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "description": "Max rows per list output (1-50).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per token/reason/sketch char cap (1-1000).", "required": False, "default": 300},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a step list was parsed and ordering ran (a cyclic/unresolved result is valid).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "ready", "type": "boolean", "description": "True when the steps were reordered without cycles and with no unresolved tokens.", "required": True},
        {"name": "ordered", "type": "boolean", "description": "True when the returned order differs from the input order.", "required": False},
        {"name": "step_count", "type": "integer", "description": "Steps consumed.", "required": False},
        {"name": "moved_count", "type": "integer", "description": "Number of steps whose position changed.", "required": False},
        {"name": "ordered_steps", "type": "string", "description": "Capped JSON step list in dependency order, ready for plan_validate/workflow; empty on a cycle.", "required": False},
        {"name": "moves", "type": "list", "description": "Capped [{app_id, from, to, reason}] rows for steps that moved.", "required": False},
        {"name": "unresolved", "type": "list", "description": "Capped tokens with no producer and no seed, each {token, step, reason}.", "required": False},
        {"name": "cycles", "type": "list", "description": "Capped lists of step labels forming a dependency cycle, or empty.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{from, to, app_id, tab_label, consumes, produces}] rows, one per input step.", "required": False},
        {"name": "next_hint", "type": "string", "description": "Ready-to-paste plan_validate.params sketch when ready, else a short fix hint.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when steps/rows/tokens/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/malformed steps, a step missing app_id or invalid op.", "required": False},
    ],
    "config_schema": [
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Maximum steps consumed (1-50).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum rows per list output (1-50).", "required": False, "default": 20},
        {"name": "stable", "type": "boolean", "label": "Stable Order", "description": "Preserve input order where no dependency forces a move.", "required": False, "default": True},
    ],
}
```

## Handler plan (`handler.py`)
- Class `StepOrdererHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no I/O, no network.
- **Input:** accept `steps` / `produces` / `seed_fields` as native lists/objects
  or JSON strings; cap at `max_steps`; a non-list step set, a non-dict step, or
  a step missing a non-empty `app_id` is a clean `success=False` error.
  `tab_label` defaults to a stable `s<i>` derived from the original position
  (so tokens survive reordering). `op=clear` resets the tab.
- **Produces map:** merge a top-level `produces` object with each step's
  optional `_produces` field list; normalize values to a capped set of field
  names; `*` is a wildcard meaning "this step produces any requested field";
  a step with neither produces nothing. Unknown `tab_label` keys are ignored
  (surfaced in `rows`, never fatal).
- **Consumption tokens:** regex `\{\{\s*([A-Za-z_][A-Za-z0-9_.-]*)\s*\}\}`
  over the JSON-serialized `params` of each step (text capped first); split on
  the last `.` into `(label, field)`; a bare token maps to `(label, "*")`.
  At most `max_chars`-bounded tokens/step retained.
- **Edges:** for each `(label, field)` consumed by step `i`, find producers
  whose `tab_label == label` and whose produced fields include `field` or `*`.
  If a producer has original index `j > i`, add edge `j → i` (pick the nearest
  such producer to minimize movement) with a reason naming the token. If no
  producer exists and the label/field is not in `seed_fields`, add a capped
  `unresolved` entry. If a producer is itself the consumer (`i == j`), add to
  `unresolved` as a self-reference.
- **Sort:** Kahn's algorithm with a min-heap keyed by original index when
  `stable=true` (else by insertion order), so the result is deterministic and
  changes only what dependencies require. On a cycle, report `ordered=false`,
  `ready=false`, the capped `cycles` (labels in the cycle), and leave
  `ordered_steps` empty. Otherwise `ready = (no unresolved and no cycle)` and
  `ordered_steps` is a capped JSON list of the original step dicts in the new
  order (the internal `_produces` helper key is stripped from the emitted
  steps so the sketch matches `recipe_book`/`workflow` shape).
- **Output shaping:** `moves` compares original vs new indices with a reason;
  `rows` gives a before/after view per step; `next_hint` is a ready-to-paste
  `plan_validate.params` sketch (`{"steps": <ordered_steps>}`) when ready, else
  a short "resolve <token> / break <cycle>" hint. All lists/chars capped;
  `truncated` set when any cap bites. A cyclic/unresolved result is still
  `success=true` (a valid audit finding).
- **State / echo:** last result echoed into this app's own tab via
  `_update_tabs` under the same `_tab_label` (the `plan_validate`/`context_audit`
  pattern) so a human can read the ordering after the context rebuild. Harness
  keys trusted (#107); caps via `ctx.get_app_config` with in-action fallback.
- **generate_interface:** `interface.build_interface` — header
  `[step_orderer] (label)`, `Steps: N  Moved: M  Ready: <bool>  Ordered: <bool>  Unresolved: U  Cycles: C`,
  capped `<from>→<to> <app_id> — <reason>` move rows, `Unresolved:` and `Cycles:`
  lines, and a capped `Next: <next_hint>` line via `output.truncate_lines`
  (~50 lines). Empty hint:
  `execute with {"steps":[{"app_id":"csv_table","tab_label":"s1"},{"app_id":"data_join","tab_label":"s2","params":{"on":"{{s1.rows}}"}}],"produces":{"s1":["rows"]}}`.
- **get_action_summary:** `step_orderer: ready=<bool> moved=M steps=N unresolved=U cycles=C`.
- **Safety:** deterministic, read-only, stdlib only; no files/shell/network I/O,
  no writes, no execution, no secrets; bounded steps/rows/tokens/chars; never
  mutates another tab. No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `step_orderer`.
2. `{"open_app": "step_orderer", "params": {}}` → READ header + "Not executed
   yet" hint.
3. Two steps: `s1 = data_join` consuming `{{s2.rows}}`, `s2 = csv_table`
   producing `rows`; `{"op":"order","steps":[...],"produces":{"s2":["rows"]}}`
   → READ `Moved: 1`, `Ordered: yes`, `Ready: yes`, a move row
   `s2 1→0 — produces rows for data_join`, and `ordered_steps` with `csv_table`
   first.
4. Paste `next_hint` into `plan_validate` → READ a clean valid plan (hand-off
   observed end to end); paste `ordered_steps` into `workflow(recipe=custom)` →
   READ staged tabs in dependency order.
5. Already-correct order → READ `Moved: 0`, `Ordered: no`, `Ready: yes`, empty
   `moves`.
6. Two steps that consume each other's fields → READ `Ready: no`, a populated
   `cycles` list, empty `ordered_steps`, and a "break cycle" `next_hint`.
7. A step consuming `{{ghost.value}}` with no producer → READ an `unresolved`
   entry and `Ready: no`; add `"seed_fields":["ghost.value"]` → re-order →
   READ it resolved and `Ready: yes`.
8. Declare production via per-step `_produces` instead of the top-level
   `produces` map → READ the same reordering and that `_produces` was stripped
   from the emitted `ordered_steps`.
9. `{"steps":"not json"}`, `{"steps":[{"tab_label":"x"}]}` (missing app_id)
   and `{"op":"nope"}` → READ clean `success=False` errors; `{"max_steps":1}`
   on a longer plan → READ `truncated=True` with one row; `{"op":"clear"}` →
   READ header reset.
10. `{"list_tabs":true}` → confirm a single orderer tab; `{"close_tab":"<id>"}` →
    close loop.

## Owning dept: **media**
Rationale: it is the missing *ordering* primitive of the compose control
surface, beside `recipe_book` (store), `plan_validate` (validate) and
`plan_dryrun` (rehearse). It turns the unbound-reference finding those tools
already emit into a concrete, stable dependency order, so a valid recipe is no
longer rebuilt and re-broken every turn — the core "composing existing apps"
weakness. Stdlib, tab-state, no I/O, no new shared helper. Queue rank:
**behind the current pending media backlog, not first** — media already carries
a deep queue (`data_profile`, `capability_match`, `step_check`, `contract_diff`,
`contract_ledger`, `param_bridge`, `plan_dryrun`, `run_checkpoint`,
`failure_recovery`, `context_audit`, plus `run_log`/`run_budget`). Those make a
plan correct, observable, governable and hygienic first; this is a cheap
follow-up that removes the manual reordering step once a step list exists.
Distinct from all of them — none computes an order.
