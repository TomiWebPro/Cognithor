# Proposal: `branch_gate` (media)

Status: accepted by gate (2026-11-17) — built by dept/media and merged to main by gate (2026-11-17); live in `apps/branch_gate/`. See `proposals/README.md`.

## Purpose (the weakness)
The composition stack is now complete as a *pipeline*: mem's `task_board`
plans, `recipe_book` saves step lists, `workflow` fans them out into staged tabs,
`stage_digest` collects, `data_join` merges row-sets and `handoff_card` (pending)
passes named values between steps. But every one of these is **linear or
fan-out** — there is no conditional control-flow primitive. In practice agents:

1. **Hand-evaluate branches** — after a stage, "if `ok` is false, retry/do X else
   do Y" is decided in the agent's own turn by re-reading tab results, so the
   same decision is reconstructed every turn and can flip between turns.
2. **Mis-route recipes** — a `recipe_book` recipe is a fixed step list; there is
   no way to encode a guard on a captured value, so the agent either runs the
   wrong branch or writes a new recipe for every outcome.
3. **Cannot chain decisions** — `handoff_card.bind` emits params for one target
   unconditionally; nothing maps *which* target (and which params) to run based
   on the data actually produced.

`branch_gate` is a per-agent, tab-state **conditional router**: define a named
set of branches, each with conditions over named fields (`eq`/`ne`/`contains`/
`gt`/`lt`/`exists`) and a target `{app_id, params?}`; `eval` a context (explicit
`context` dict, optionally merged from a `handoff_card` card or allowlisted
live-tab fields) and emit the first matching branch plus a ready-to-paste
`next_params` sketch for that target app, falling back to `default_branch`. It
is distinct from `workflow` (linear staged fan-out, no conditions),
`handoff_card` (stores/binds values, no branching) and `data_join` (row-set
merge, not control flow). Tab-state only, read-only on other tabs, bounded and
human-observable in the simulator.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "branch_gate",
    "name": "Branch Gate",
    "description": (
        "Per-agent tab-state conditional router: evaluate field conditions over "
        "an explicit context (or a handoff_card card / live-tab fields) and emit "
        "the matching branch's app_id + ready-to-paste params, or a default. "
        "No filesystem/network I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔀",
    "parameters": [
        {"name": "op", "type": "string", "description": "set|eval|list|get|clear (default eval).", "required": False, "default": "eval", "enum": ["set", "eval", "list", "get", "clear"]},
        {"name": "name", "type": "string", "description": "Branch-set name for set/get/clear.", "required": False},
        {"name": "conditions", "type": "list", "description": "For set: [{field, op, value}] with op in eq|ne|contains|gt|lt|exists.", "required": False},
        {"name": "branches", "type": "object", "description": "For set: {branch_name: {app_id, params?}} mapping.", "required": False},
        {"name": "default_branch", "type": "string", "description": "For set: branch_name used when no condition matches.", "required": False},
        {"name": "context", "type": "object", "description": "For eval: {field: value} explicit offline context (primary path).", "required": False},
        {"name": "card", "type": "string", "description": "For eval: handoff_card card name to merge into context (optional).", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent whose tabs are read for optional live-tab fields.", "required": False},
        {"name": "tab_label", "type": "string", "description": "Open tab label to read allowlisted fields from (live path).", "required": False},
        {"name": "max_branches", "type": "integer", "description": "Branches per set (max 12).", "required": False, "default": 6},
        {"name": "max_conditions", "type": "integer", "description": "Conditions per branch (max 12).", "required": False, "default": 4},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Branch-set name.", "required": False},
        {"name": "branch_sets", "type": "list", "description": "Capped [{name, branches, default_branch}] rows (op=list).", "required": False},
        {"name": "branch_name", "type": "string", "description": "Chosen branch name (op=eval).", "required": False},
        {"name": "chosen", "type": "object", "description": "Chosen branch {app_id, params}.", "required": False},
        {"name": "matched_conditions", "type": "list", "description": "Capped [{field, op, value, actual}] rows that matched.", "required": False},
        {"name": "next_params", "type": "string", "description": "Capped JSON {app_id, params} ready to paste as the target app's execute action (op=eval).", "required": False},
        {"name": "used_default", "type": "boolean", "description": "True when default_branch was used.", "required": False},
        {"name": "error", "type": "string", "description": "Error on invalid op, unknown name, bad condition or missing context.", "required": False},
    ],
    "config_schema": [
        {"name": "max_branches", "type": "integer", "label": "Max Branches", "description": "Maximum branches per set (1-12).", "required": False, "default": 6},
        {"name": "max_conditions", "type": "integer", "label": "Max Conditions", "description": "Maximum conditions per branch (1-12).", "required": False, "default": 4},
        {"name": "max_chars", "type": "integer", "label": "Max Field Chars", "description": "Per field-value char cap (max 1000).", "required": False, "default": 300},
    ],
}
```

## Handler plan (`handler.py`)
- Class `BranchGateHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no I/O.
- **State:** named branch sets are stored in `params` as
  `{name: {conditions, branches, default_branch}}`; after each mutating op the
  handler returns `_update_tabs` rewriting this app's own tab params with the
  new state under the same `_tab_label` (the `task_board`/`handoff_card`
  pattern), so gates survive the per-turn context rebuild. Per-agent, per-tab —
  no shared mutable state.
- **set:** validate `name`, `branches` (map of `branch_name → {app_id, params?}`),
  `conditions` (`[{field, op, value}]`, `op` in the fixed enum) and
  `default_branch` (must name a branch); enforce `max_branches`/
  `max_conditions`; reject empty/invalid input with a clean error. Unknown
  condition op → clean error (never silently treat as true).
- **eval:** build the context from explicit `context` (primary offline path);
  when `card` is given, merge allowlisted fields of that `handoff_card` card —
  read from tab state (or via the accepted `apps/_lib/tabs.py` helper when
  landed, offline fallback otherwise) — under their field names. Cap/truncate
  values via `output.truncate_text(max_chars)`. For each branch in insertion
  order, evaluate its conditions against the context: `eq`/`ne` on
  stringified values, `contains` (substring / list membership), `gt`/`lt`
  (numeric when both parse as numbers, else string compare), `exists`
  (field present and non-empty); all conditions must pass. The first matching
  branch wins; otherwise use `default_branch` and set `used_default=True`.
  Emit `chosen`, `matched_conditions`, and `next_params` = capped JSON
  `{"app_id": ..., "params": ...}` ready to paste as the target app's `execute`
  action. Empty context with no card → clean `success=False` error.
- **list / get / clear:** inspect or remove stored branch sets; unknown name →
  clean error.
- **generate_interface:** `interface.build_interface` — header
  `[branch_gate] (label)`, `Gate: <name>  Branches: N`, a last-decision line
  `Branch: <name> (used_default=…)`, a `Next: <app_id>` line and the
  `next_params` JSON, then capped branch rows via `output.truncate_lines`
  (~25 lines). Empty hint: `execute with {"op": "eval", "context": {...}}`.
- **get_action_summary:** `branch_gate: <op> -> branch=<name> default=<bool>`.
- **Safety:** deterministic, tab-state only; the live/card path is read-only on
  other tabs; no writes to files, no shell, no network, no secrets; bounded
  branches/conditions/values. Relies on the already-accepted `_lib/tabs.py`
  request in `proposals/_lib-requests.md` (gate owns `_lib/`); no *new* shared
  helper.

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `branch_gate`.
2. `{"open_app": "branch_gate", "params": {}}` → READ header + `Branches: 0` +
   "Not executed yet" hint.
3. `{"command": "execute", "app_id": "branch_gate", "action": {"op": "set", "name": "on_result", "conditions": [{"field": "ok", "op": "eq", "value": true}], "branches": {"fix": {"app_id": "edit_file", "params": {}}, "ship": {"app_id": "git", "params": {}}}, "default_branch": "ship"}}`
   → READ `Gate: on_result  Branches: 2`.
4. `{"op": "eval", "context": {"ok": true}}` → READ `Branch: fix`,
   `Next: edit_file` and a `next_params` JSON sketch ready to paste into
   `edit_file`'s execute action.
5. `{"op": "eval", "context": {"ok": false}}` → READ `Branch: ship`,
   `used_default=True`, `Next: git`.
6. Multi-condition test: add a branch whose conditions are
   `[{"field": "status", "op": "eq", "value": 200}, {"field": "url", "op": "exists"}]`
   and eval against a matching vs a partial context → READ the branch matches
   only when *all* conditions pass; READ `matched_conditions` rows.
7. Card path: run `handoff_card` first to capture `{"ok": true}`, then
   `{"op": "eval", "name": "on_result", "card": "res1"}` → READ the same
   `fix` branch from the card's fields (offline `context` remains the fallback).
8. `{"op": "eval"}` with no context → READ clean `success=False`; a `set` with
   an invalid condition op → READ clean error; `{"op": "get", "name": "nope"}`
   → READ clean error; `{"op": "clear"}` → READ empty.
9. `{"list_tabs": true}` → confirm `_update_tabs` kept a single gate tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **media**
Rationale: it is composition control-flow beside media's `workflow`,
`recipe_book`, `stage_digest`, `data_join` and the pending `handoff_card` — the
missing if/else primitive that lets recipes route on the data actually produced.
Tab-state only, read-only on other tabs, no core edits, no new shared helper.
Queue rank: **second in the media queue**, directly behind the pending
`handoff_card` — `handoff_card` produces the named values and `branch_gate`
consumes them to choose the next app/params, turning linear recipes into
data-driven ones without any new helper or core change.
