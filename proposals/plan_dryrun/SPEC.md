# Proposal: `plan_dryrun` (media)

Status: accepted by gate (2026-11-18) — built by dept/media (commit ed4f0f4; media-check #6799 per-app verdict PASS) and merged to main by gate (2026-11-18, merge 61717db); live in `apps/plan_dryrun/`, checked off in `BATCH-QUEUE.md` and listed in README. Gate's post-merge `tests/sim_observe.py` (exit 0, all manifests OK, 93 catalog apps) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)
The compose loop can define, validate, route, repeat and govern multi-app
runs — but it never **rehearses the data flowing through them**:

1. **Static validation is not runtime rehearsal.** `plan_validate` checks that
   `{{token}}` references resolve to an earlier step's `tab_label`, that app_ids
   are known and param types look right. It never asks whether the *field*
   referenced (`{{research.rows}}`) is actually produced by that earlier step,
   or whether the sample value arriving at step 4 has the type step 4 expects.
   A recipe can be structurally valid and still break at step 4.
2. **`param_bridge` fixes one hop, not the whole chain.** It maps and coerces a
   single source object into one target's params with a `valid` flag. There is
   no app that threads a sample value across an entire step list and reports
   the first hop where the shape breaks — so agents launch `workflow` and
   discover the mismatch only after three tabs have been staged.
3. **Partial staged tabs are the failure mode the whole loop fears.**
   `failure_recovery`/`run_checkpoint` (pending) plan how to resume, and
   `context_audit` (pending) prunes the debris, but nothing prevents the
   mid-run failure cheaply. A human stepping through the simulator also has no
   per-step trace showing where a value was substituted, left unresolved, or
   type-mismatched.

`plan_dryrun` is a read-only, deterministic **whole-plan data-flow rehearsal**:
given the same `steps` list that `plan_validate`/`workflow` consume, plus
`samples_json` (`{label: {field: value}}`), optional `produces_json`
(`{label: {field: type}}`) and an optional `schema_json`
(`{app_id: {param: type}}`), it walks the plan, expands `{{label.field}}`
tokens using sample/produced values, checks types, and emits a capped per-step
`trace` (resolved params, unresolved tokens, issues), a `dry_ok` flag,
`first_failure`, capped `issues`, and a `workflow_params` sketch ready to paste
when the dry run is clean. Stdlib (`json`/`re`), stateless, fully
human-observable in the simulator. Distinct from `plan_validate` (static shape
only), `param_bridge` (single hop) and `workflow` (real execution). No I/O, no
new shared helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "plan_dryrun",
    "name": "Plan Dry Run",
    "description": (
        "Read-only whole-plan data-flow rehearsal: expand {{label.field}} tokens "
        "in a workflow step list from sample/produced values, check types, emit "
        "a capped per-step trace, dry_ok, first_failure, issues and a ready-to-"
        "paste workflow_params sketch when clean. Offline, stdlib, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧪",
    "parameters": [
        {"name": "steps", "type": "string", "description": "JSON string list of {app_id, tab_label?, params?} (recipe_book.export stepsJson); a list is also accepted.", "required": False},
        {"name": "samples_json", "type": "string", "description": "JSON object {label: {field: value}} of sample outputs keyed by producing step's tab_label.", "required": False, "default": "{}"},
        {"name": "produces_json", "type": "string", "description": "JSON object {label: {field: type}} declaring fields each label produces (typed placeholders when no sample).", "required": False, "default": "{}"},
        {"name": "schema_json", "type": "string", "description": "JSON object {app_id: {param: type}} optional param type contract (string|integer|number|boolean|list|object).", "required": False, "default": "{}"},
        {"name": "strict", "type": "boolean", "description": "Unresolved token or type mismatch forces dry_ok=false (default true).", "required": False, "default": True},
        {"name": "max_steps", "type": "integer", "description": "Max steps rehearsed (1-30).", "required": False, "default": 12},
        {"name": "max_issues", "type": "integer", "description": "Max issue rows retained (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Total steps JSON cap (max 20000).", "required": False, "default": 4000},
        {"name": "max_value_chars", "type": "integer", "description": "Per resolved-param/issue text cap (1-200).", "required": False, "default": 80},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a plan was parsed and rehearsed (dry_ok may be false).", "required": True},
        {"name": "dry_ok", "type": "boolean", "description": "True when no error-severity issue fired (safe to paste into workflow).", "required": True},
        {"name": "step_count", "type": "integer", "description": "Steps rehearsed.", "required": False},
        {"name": "resolved_count", "type": "integer", "description": "Tokens successfully substituted from samples/produced values.", "required": False},
        {"name": "issue_count", "type": "integer", "description": "Issue rows retained.", "required": False},
        {"name": "trace", "type": "list", "description": "Capped [{step, app_id, resolved_params, resolved, issues}] rows, in plan order.", "required": False},
        {"name": "issues", "type": "list", "description": "Capped [{step, app_id, param, token, reason, severity}] rows.", "required": False},
        {"name": "first_failure", "type": "integer", "description": "1-based step of the first error-severity issue, or 0.", "required": False},
        {"name": "workflow_params", "type": "string", "description": "Capped JSON {steps} ready for workflow(recipe=custom) when dry_ok, else empty.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when steps/issues/values were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/malformed steps, non-list/non-dict entries or bad sample/produce/schema JSON.", "required": False},
    ],
    "config_schema": [
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Maximum steps rehearsed (1-30).", "required": False, "default": 12},
        {"name": "max_issues", "type": "integer", "label": "Max Issues", "description": "Maximum issue rows retained (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Cap on steps JSON parsed (max 20000).", "required": False, "default": 4000},
    ],
}
```

## Handler plan (`handler.py`)
- Class `PlanDryrunHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no file/shell/network I/O, no writes.
- **Stateless:** like `plan_validate`, a dry run is pure over its inputs; the
  result is echoed into this app's own tab via `_update_tabs` so a human can
  read the trace in context, but no cross-turn state is required (no new #115
  global). Harness keys trusted/injected (#107); caps via `ctx.get_app_config`
  with an in-action fallback.
- **Input:** accept `steps` as a JSON string or list (cap `max_chars`,
  `json.loads`, clean error on malformed/non-list); each entry must be a dict
  with a string `app_id`, else clean error; cap at `max_steps` and set
  `truncated`. Parse `samples_json`/`produces_json`/`schema_json` as capped
  JSON objects; a non-object is a clean error. Build the known-value universe
  from `samples` (concrete values) plus `produces` (typed placeholders for
  declared fields with no sample).
- **Rehearsal (per step, in order):**
  - For each `params` value that is a string, find `{{label.field}}` tokens
    (`re.findall`, capped). For each token: if `known[label][field]` exists,
    substitute a capped `repr`/JSON of the sample value (typed placeholder
    when from `produces`) and count it as resolved; otherwise emit an
    `unresolved_ref` issue (`reason: label.field not produced by any earlier
    step`) with severity `error` in `strict` mode.
  - If `schema_json[app_id]` exists, type-check each resolved top-level param
    against the declared type (`string|integer|number|boolean|list|object`);
    a mismatch emits `type_mismatch` (error in strict mode). Non-token literal
    params are type-checked too, so a plain `"count": "abc"` against
    `integer` is caught.
  - Append a capped trace row `{step, app_id, resolved_params, resolved,
    issues}` with the substituted params rendered as a short JSON sketch.
  - Stop recording new error issues after `max_issues`, but keep walking so
    the full step count is reported; `first_failure` = first error step.
- **Result:** `dry_ok = (no error-severity issues)`; `workflow_params` = capped
  JSON `{"steps": <original steps>}` when `dry_ok`, else empty (so a failed
  dry run never produces a pasteable recipe). `truncated` set when any cap hit.
- **generate_interface:** `interface.build_interface` — header
  `[plan_dryrun] (label)`, `Steps: <n>  Resolved: <r>  Dry OK: <yes/no> 
  First failure: <s>`, capped `step <i> <app_id>: <resolved sketch>` rows,
  capped `issue: <token/param> — <reason>` rows and a
  `Workflow: <workflow_params>` hint via `output.truncate_lines` (~50 lines).
  Empty hint: `execute with {"steps": "[{\"app_id\":\"fetch_url\",\"tab_label\":\"page\",\"params\":{\"url\":\"https://example.com\"}},{\"app_id\":\"html_to_text\",\"params\":{\"text\":\"{{page.body}}\"}}]", "samples_json": "{\"page\":{\"body\":\"hello\"}}"}`.
- **get_action_summary:** `plan_dryrun: dry_ok=<yes/no> steps=<n> issues=<k>`.
- **Safety:** deterministic, read-only, stdlib only; `json`/`re` string
  substitution into a display sketch only (never executes an app, never opens
  tabs); no I/O, no writes, no secrets; bounded steps/issues/values/chars,
  tokens length-capped (ReDoS lens #109). Never mutates a tab other than its
  own. No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `plan_dryrun`.
2. `{"open_app": "plan_dryrun", "params": {}}` → READ header + "Not executed
   yet" hint.
3. A valid 3-step recipe (e.g. `web_search`→`fetch_url`→`html_to_text`) whose
   step-2/3 params use `{{label.field}}` tokens, with `samples_json` covering
   every token and `produces_json` declaring the fields → `execute` → READ
   `dry_ok=true`, a per-step `trace` with substituted values, `resolved_count`
   matching the token count, and a ready-to-paste `workflow_params`.
4. Change step 3 to reference `{{research.rows}}` while `produces_json` only
   declares `research.claims` → READ an `unresolved_ref` issue at step 3,
   `first_failure=3`, `dry_ok=false`, `workflow_params` empty.
5. Supply a sample of the wrong type (e.g. string `"5"` for an `integer`
   schema param) → READ a `type_mismatch` issue on that step; a literal
   `"count":"abc"` against `integer` → READ the same class of issue.
6. `{"strict": false}` on the failing plan → READ `dry_ok=true` with the same
   issues retained as warnings and `workflow_params` populated.
7. `{"steps": "not json"}`, a JSON object instead of list, a non-dict entry,
   and malformed `samples_json`/`schema_json` → READ clean `success=False`
   errors.
8. `{"max_steps":1}` / `{"max_issues":1}` / `{"max_value_chars":8}` on a
   3-step/3-issue plan → READ `truncated=True` and capped trace/issues.
9. Paste `workflow_params` from step 3 into `workflow(recipe=custom)` → READ the
   staged tabs (composition check).
10. `{"list_tabs": true}` → confirm `_update_tabs` kept a single dry-run tab;
    `{"close_tab": "<id>"}` → close loop.

## Owning dept: **media**
Rationale: it is the missing whole-plan rehearsal of the compose loop, beside
`plan_validate` (static shape), `param_bridge` (single hop) and `workflow`
(real execution) — stateless, stdlib, tab-state, no new shared helper, and it
prevents the partial-staged-tab failure before it happens.
Queue rank: **second in the media queue — behind `param_bridge` (first)**.
`param_bridge` is the foundational single-hop data adapter this generalizes
across a whole plan; `plan_dryrun` then precedes the pending governance apps
(`run_log`, `run_budget`, `failure_recovery`, `context_audit`,
`run_checkpoint`) because it stops a bad recipe before they have to record,
budget, recover, prune or resume it. Distinct from `plan_validate` (checks
shape, not field existence/types) and `workflow` (executes instead of
rehearsing).
