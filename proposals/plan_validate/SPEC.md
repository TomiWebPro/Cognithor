# Proposal: `plan_validate` (media)

Status: proposed by ideate (2026-11-17) — ranked fourth in `queues/media.md`
(after the pending `handoff_card`, `branch_gate` and `loop_control`); pending
gate acceptance + build. See `proposals/README.md`.

## Purpose (the weakness)
The composition stack has a step for every *move*: mem's `task_board` plans,
`recipe_book` saves step lists, `workflow` fans them out into staged tabs,
`stage_digest` collects, `data_join` merges row-sets, `handoff_card` passes named
values, `branch_gate` routes if/else and `loop_control` repeats. What it lacks is
a **pre-flight check** before a recipe or workflow is launched. Agents:

1. **Launch invalid recipes** — a step names a misspelled/nonexistent `app_id`,
   so `workflow` opens some staged tabs then fails midway, leaving a partial,
   confusing pipeline that must be unwound.
2. **Pass malformed params** — a param of the wrong shape or type is not caught
   until the target app's `execute`, wasting a turn and polluting the context
   with an error tab for every retry.
3. **Compose dead or unbound steps** — a duplicate consecutive step does nothing,
   and a `{{card:X}}`/tab_label reference to a value no earlier step produced
   only fails at bind time; both are easy to miss when the context is rebuilt
   from scratch each turn.

`plan_validate` is a read-only, deterministic **pre-flight validator**: given a
step list (JSON `steps` from `recipe_book.export`, or an inline list) it checks
every `app_id` against a supplied allowlist, validates param shapes/types against
an optional lightweight `param_schema`, flags duplicate-consecutive and
unbound-reference steps, enforces a step cap, and emits a `{valid, issues,
normalized_steps}` result plus a `workflow_params` sketch ready to paste into
`workflow(recipe=custom)` when valid. It does not run the plan — it inspects it.
Distinct from `recipe_book` (storage/export) and `workflow` (execution).
Tab-state only, stdlib, no I/O, no new helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "plan_validate",
    "name": "Plan Validate",
    "description": (
        "Read-only pre-flight validator for recipe/workflow step lists: check "
        "app_ids against an allowlist, param shapes against an optional schema, "
        "flag duplicate/unbound steps, enforce caps, and emit a valid flag, "
        "capped issues and a workflow_params sketch. No execution or I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "✅",
    "parameters": [
        {"name": "steps", "type": "string", "description": "JSON string list of {app_id, tab_label?, params?} (e.g. recipe_book.export stepsJson); a list is also accepted.", "required": False},
        {"name": "known_apps", "type": "list", "description": "Allowlist of valid app_ids; unknown_app issues are skipped when empty.", "required": False},
        {"name": "param_schema", "type": "object", "description": "Optional {app_id: {param: 'string'|'integer'|'boolean'|'list'|'object'|'number'}} type map.", "required": False},
        {"name": "strict", "type": "boolean", "description": "Treat unknown_app/bad_param as errors that force valid=false (default true).", "required": False, "default": True},
        {"name": "max_steps", "type": "integer", "description": "Max steps validated (1-30).", "required": False, "default": 12},
        {"name": "max_issues", "type": "integer", "description": "Max issue rows retained (1-30).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "description": "Total steps JSON cap (max 20000).", "required": False, "default": 4000},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a step list was parsed and validated.", "required": True},
        {"name": "valid", "type": "boolean", "description": "True when no error-severity issues were found (safe to run in workflow).", "required": True},
        {"name": "issues", "type": "list", "description": "Capped [{step, severity, app_id, reason}] rows.", "required": False},
        {"name": "issue_count", "type": "integer", "description": "Number of issues retained.", "required": False},
        {"name": "step_count", "type": "integer", "description": "Number of steps inspected.", "required": False},
        {"name": "normalized_steps", "type": "list", "description": "Capped sanitised steps that passed validation.", "required": False},
        {"name": "workflow_params", "type": "string", "description": "Capped JSON {steps: normalized_steps} ready to paste into workflow(recipe=custom) when valid, else empty.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when steps or issues were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/malformed steps JSON, non-list or non-dict step entries.", "required": False},
    ],
    "config_schema": [
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Maximum steps validated (1-30).", "required": False, "default": 12},
        {"name": "max_issues", "type": "integer", "label": "Max Issues", "description": "Maximum issue rows retained (1-30).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Cap on steps JSON parsed (max 20000).", "required": False, "default": 4000},
    ],
}
```

## Handler plan (`handler.py`)
- Class `PlanValidateHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no I/O.
- **Input:** accept `steps` as a JSON string (from `recipe_book.export`) or a
  list; cap at `max_chars`; `json.loads` with a clean error on malformed/non-list
  input. Each entry must be a dict with a string `app_id`, else a clean error.
  Cap entries at `max_steps` (set `truncated` when exceeded).
- **Checks per step (in order):** 1) `app_id` not in `known_apps` (when provided)
  → `unknown_app` issue; 2) `params` not a dict, or any param whose type
  mismatches `param_schema[app_id]` → `bad_param` issue; 3) a param string value
  containing a `{{token}}`/tab_label reference to a name not produced by an
  earlier step's `tab_label` → `unbound_ref` issue; 4) same `app_id` **and** same
  `tab_label` as the immediately previous step → `redundant_step` issue.
  Track produced `tab_label`s across earlier steps. Cap issue rows via
  `max_issues`; issue severity is `error` for `unknown_app`/`bad_param` in
  `strict` mode, otherwise `warning`.
- **Result:** `valid = (no error-severity issues)`; `normalized_steps` = capped
  sanitised steps (truncated text values); `workflow_params` = capped JSON
  `{"steps": normalized_steps}` when `valid`, else empty. A pasted
  `workflow(recipe=custom)` action sketch is shown in the interface.
  Execution result is echoed into `_update_tabs` self-tab when `_tab_label` is
  present (standard pattern).
- **generate_interface:** `interface.build_interface` — header
  `[plan_validate] (label)`, `Valid: <bool>  Steps: N  Issues: M`, capped
  `step[k] <severity> <app_id>: <reason>` rows and capped `workflow_params`, via
  `output.truncate_lines` (~35 lines). Empty hint: `execute with {"steps":
  "[{\"app_id\": \"file_search\", \"params\": {...}}]", "known_apps": [...]}`.
- **get_action_summary:** `plan_validate: valid=<bool> steps=N issues=M`.
- **Safety:** read-only, deterministic, stdlib only; no file/shell/network I/O,
  no writes, no execution, no secrets; bounded steps/issues/chars. No new shared
  helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `plan_validate`.
2. `{"open_app": "plan_validate", "params": {}}` → READ header + "Not executed
   yet" hint.
3. `{"command": "execute", "app_id": "plan_validate", "action": {"steps": "[{\"app_id\":\"file_search\",\"tab_label\":\"hits\",\"params\":{}},{\"app_id\":\"read_from_file\",\"params\":{}}]", "known_apps": ["file_search", "read_from_file", "edit_file"]}}`
   → READ `valid=true`, `Steps: 2`, `Issues: 0`, and a `workflow_params` JSON
   sketch ready to paste into `workflow(recipe=custom)`.
4. Add a step `{"app_id": "not_an_app"}` → READ `valid=false` and an
   `unknown_app` issue on that step index.
5. Supply `param_schema: {"read_from_file": {"path": "string"}}` and a step with
   `params: {"path": 123}` → READ a `bad_param` issue and `valid=false`.
6. A step whose `params` contain `{"q": "{{card:hits}}"}` with no earlier step
   producing `hits` → READ an `unbound_ref` issue; after adding a `hits`
   tab_label earlier → READ that the issue disappears.
7. Two identical consecutive steps with the same `tab_label` → READ a
   `redundant_step` warning (valid stays true in default non-strict handling of
   warnings).
8. `{"steps": 5}` and malformed JSON → READ clean `success=false` errors;
   `max_steps=1` on a 3-step plan → READ `truncated=true`.
9. `{"list_tabs": true}` → confirm `_update_tabs` kept a single validator tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **media**
Rationale: it is the pre-flight gate for media's compose stack, beside
`recipe_book` (exports the steps), `workflow` (runs them), `handoff_card` and
`branch_gate`/`loop_control` (the values/control those steps reference); it is
stdlib-only, tab-state, and needs no new shared helper. Queue rank: **fourth in
the media queue**, directly behind the pending `handoff_card` (named values),
`branch_gate` (if/else) and `loop_control` (for/while) — once those three give
recipes data-driven control flow, this validator catches malformed/cyclic plans
*before* `workflow` fans them out, so agents stop launching pipelines that fail
midway and leave partial staged tabs.
