# Proposal: `param_bridge` (media)

Status: accepted by gate (2026-11-17) — built by dept/media (commit d380e59; media-check #6799 per-app verdict PASS) and merged to main by gate (2026-11-18, merge 61717db); live in `apps/param_bridge/`, checked off in `BATCH-QUEUE.md` and listed in README. Gate's post-merge `tests/sim_observe.py` (exit 0, all manifests OK, 93 catalog apps) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)
The compose loop has control flow (`branch_gate` if/else, `loop_control`
for/while), data plumbing (`handoff_card` named values, `data_join` row merge,
`workflow` fan-out, `stage_digest` collect), governance (`run_log`,
`run_budget`, `failure_recovery`, `context_audit`, `run_checkpoint`) and
pre-flight validation (`plan_validate`). What it lacks is a general
**shape/type adapter** between one app's structured output and the next app's
input params:

1. **Outputs and params rarely line up.** `answer_review` emits `issues` rows,
   `data_join` emits row sets, `evidence_matrix` emits question rows — but a
   downstream app expects a differently-shaped `params` object. Today the
   agent hand-renames fields, digs out nested values, coerces types and fills
   defaults on every hop, every turn (VISION.md lens #3).
2. **`handoff_card.bind` only covers named scalars.** It maps a stored card
   value into a target param via a flat `param_map`. It does not walk a nested
   output object, coerce `"5"`→`int`, `"true"`→`bool`, a JSON string→`list`,
   apply defaults for missing fields, or report which targets failed to map.
3. **No inspectable adapter in the simulator.** A human cannot see the mapping
   from source fields to target params, nor which coercions happened, so a
   mis-mapped pipeline fails midway and leaves partial staged tabs — exactly
   what `plan_validate` tries to prevent, but that validates a plan's *shape*,
   not the data flowing through it.

`param_bridge` is a read-only, deterministic **output→params adapter**: given a
capped `source_json` object (an app result, or a pasted handoff card) and a
capped `mapping_json` list of rules
`{target, source_path, type?, default?, required?}`, resolve each dotted
`source_path`, apply a bounded coercion (`int|float|bool|str|json|list`), take a
`default` when missing, emit the assembled target `params`, a ready-to-paste
`params_json`, counts, `coerced`/`missing` lists, an `issues` list and a `valid`
flag. Tab-state, stdlib-only, fully human-observable in the simulator.
Distinct from `handoff_card.bind` (flat scalar binding) and `plan_validate`
(validates a step list, not live data). No I/O, no new shared helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "param_bridge",
    "name": "Param Bridge",
    "description": (
        "Read-only output-to-params adapter for composed runs: resolve dotted "
        "paths from a source JSON object, coerce types, apply defaults for "
        "missing fields, emit target params + a ready-to-paste params_json, "
        "coerced/missing lists, issues and a valid flag. Offline, stdlib, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔗",
    "parameters": [
        {"name": "op", "type": "string", "description": "map|clear (default map).", "required": False, "default": "map", "enum": ["map", "clear"]},
        {"name": "source_json", "type": "string", "description": "JSON object to read fields from (app result or handoff card).", "required": False},
        {"name": "mapping_json", "type": "string", "description": "JSON list of rules {target, source_path, type?, default?, required?}. Primary input.", "required": False},
        {"name": "strict", "type": "boolean", "description": "If true, a missing required field is a clean success=False error (default false -> valid=false).", "required": False, "default": False},
        {"name": "max_fields", "type": "integer", "description": "Max mapping rules consumed (1-60).", "required": False, "default": 30},
        {"name": "max_depth", "type": "integer", "description": "Max dotted-path segments (1-8).", "required": False, "default": 5},
        {"name": "max_chars", "type": "integer", "description": "Per value/issue char cap (max 1000).", "required": False, "default": 300},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a mapping pass completed (invalid mapping in non-strict mode is valid).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "mapped_count", "type": "integer", "description": "Targets successfully populated.", "required": False},
        {"name": "params", "type": "dict", "description": "Assembled target params object.", "required": False},
        {"name": "params_json", "type": "string", "description": "Ready-to-paste JSON string of params for the target app's params field.", "required": False},
        {"name": "coerced", "type": "list", "description": "Targets whose value was type-coerced.", "required": False},
        {"name": "missing", "type": "list", "description": "Targets with a missing source path (default used when supplied).", "required": False},
        {"name": "issues", "type": "list", "description": "Capped [{target, reason}] rows for failed/uncoercible mappings.", "required": False},
        {"name": "valid", "type": "boolean", "description": "False when any required target is missing/uncoercible.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when rules/depth/values were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on malformed JSON, bad rule, or a missing required field in strict mode.", "required": False},
    ],
    "config_schema": [
        {"name": "max_fields", "type": "integer", "label": "Max Fields", "description": "Maximum mapping rules consumed (1-60).", "required": False, "default": 30},
        {"name": "max_depth", "type": "integer", "label": "Max Depth", "description": "Maximum dotted-path segments (1-8).", "required": False, "default": 5},
        {"name": "max_chars", "type": "string", "label": "Max Chars", "description": "Per value/issue char cap (1-1000).", "required": False, "default": "300"},
    ],
}
```

## Handler plan (`handler.py`)
- Class `ParamBridgeHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no file/shell/network I/O, no writes.
- **State:** last mapping echoed into this app's own tab via `_update_tabs`
  under the same `_tab_label` so it survives the per-turn context rebuild (the
  `handoff_card`/`branch_gate` tab-authoritative pattern — no new #115 global).
  An explicit `bridge_state` param wins for seed/transplant. Harness keys
  trusted/injected (#107); caps via `ctx.get_app_config` with an in-action
  fallback.
- **Input:** `op=map` requires a JSON object `source_json` and a JSON list
  `mapping_json`. A non-object source, a non-list mapping, a rule missing a
  non-empty `target`, an unknown `type`, or a `source_path` exceeding
  `max_depth` segments is a clean `success=False` error. Cap `max_fields`.
  `op=clear` resets the tab.
- **Mapping (deterministic, per rule):**
  - Resolve `source_path` by dotted-key lookup into `source_json` (lists by
    integer index); a missing path → `missing`, use `default` when supplied.
  - Coercion by `type` (only on a found value): `int`/`float` via guarded
    numeric parse, `bool` from `true/false/1/0/yes/no` (case-folded), `str`
    via `str()`, `json` via `json.loads` (an already-structured value passes
    through), `list` by wrapping a scalar / keeping a list. An uncoercible
    value → an `issues` row and (if `required`) `valid=false`; in `strict`
    mode a required miss/uncoercible is a clean `success=False` error.
  - `params[target]` = final value; `coerced` lists targets whose value changed
    type; values are char-capped. `params_json` = ready-to-paste JSON string of
    `params`. `valid` = false iff any `required` target is unresolved.
- **generate_interface:** `interface.build_interface` — header
  `[param_bridge] (label)`, `Mapped: <n>  Valid: <yes/no>  Missing: <k> 
  Coerced: <c>`, capped `target <- path (type) = value` rows, capped `issues`
  and a `Params: <params_json>` hint via `output.truncate_lines` (~50 lines).
  Empty hint: `execute with {"source_json": "{\"a\":{\"b\":5},\"flag\":\"true\"}", "mapping_json": "[{\"target\":\"count\",\"source_path\":\"a.b\",\"type\":\"int\",\"required\":true},{\"target\":\"enabled\",\"source_path\":\"flag\",\"type\":\"bool\"}]"}`.
- **get_action_summary:** `param_bridge: mapped=<n> valid=<yes/no> missing=<k>`.
- **Safety:** deterministic, read-only, stdlib only; no I/O, no writes, no
  execution, no `eval` (dotted lookup only), no secrets; bounded
  rules/depth/chars, JSON parsed with size caps. Never mutates a tab other than
  its own. No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `param_bridge`.
2. `{"open_app": "param_bridge", "params": {}}` → READ header + "Not executed
   yet" hint.
3. `map` with `source_json={"a":{"b":"5"},"flag":"true","rows":"[1,2]"}`
   and rules mapping `count`←`a.b` as `int`, `enabled`←`flag` as `bool`,
   `items`←`rows` as `json` → READ `params` with `count=5`, `enabled=True`,
   `items=[1,2]`, `coerced` listing all three and a `params_json` sketch.
4. Add a rule for a missing path with a `default` → READ it in `missing` with
   the default applied to `params`.
5. Add a missing `required` field with no default → READ `valid=false` and an
   `issues` row; repeat with `{"strict": true}` → READ a clean
   `success=False` error.
6. Supply an uncoercible value (e.g. `int` from `"abc"`) → READ an `issues`
   row and `valid=false` when required.
7. `{"source_json": "not json"}`, a JSON array instead of object, a rule
   missing `target`, an unknown `type`, and an over-deep `source_path` → READ
   clean `success=False` errors.
8. `{"max_fields": 1}` / `{"max_chars": 4}` on a 3-rule input → READ
   `truncated=True` and capped rules/values.
9. Paste `params_json` into a downstream app's `params` (e.g. `workflow` step
   or `task_board`) → READ the mapped params arriving intact; `{"op":
   "clear"}` → header reset.
10. `{"list_tabs": true}` → confirm `_update_tabs` kept a single bridge tab;
    `{"close_tab": "<id>"}` → close loop.

## Owning dept: **media**
Rationale: it is the missing data adapter of the compose loop, beside
`handoff_card` (named scalar values) and `plan_validate` (plan-shape checks) —
offline, stdlib, tab-state, no new shared helper, and it stops agents
hand-converting one app's structured output into the next app's params on
every hop.
Queue rank: **first in the media queue** — although media has other pending
compose-governance apps (`run_log`, `run_budget`, `failure_recovery`,
`context_audit`, `run_checkpoint`), this is the foundational data-shape bridge
those runs depend on: `workflow` fan-out and `handoff_card` binding move
values, but nothing maps nested output objects with type coercion and a
`valid` gate, so mis-mapped steps still fail midway. Distinct from
`handoff_card.bind` (flat scalar binding) and `plan_validate` (validates step
lists, not live data).
