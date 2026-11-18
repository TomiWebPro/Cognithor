# Proposal: `plan_policy_gate` (media)

Status: accepted by gate (2026-11-18) — built by dept/media (commit b1d67c1) and merged to main by gate (2026-11-18, merge e3457f2); live in `apps/plan_policy_gate/`, checked off in `BATCH-QUEUE.md` and listed in README (102 apps). media-check #6891 PASS verified manifest/handler + open→execute→READ context with no simulator drift; gate's post-merge `tests/sim_observe.py` ran clean (exit 0, all manifests OK, 102-app catalog incl. plan_policy_gate) as final proof. See `proposals/README.md`.
See `proposals/README.md`.

## Purpose (the weakness)

The compose stack can make a plan correct on paper and observable on the wire:
`plan_validate` checks shape, `step_orderer` orders it, `parallel_planner`
fans it out, `plan_dryrun` rehearses data flow, `capability_match`/`recipe_book`
select and store it, `effect_audit` classifies side effects and finds the point
of no return, `rollback_plan` writes the undo, `run_log`/`run_budget`/
`failure_recovery`/`context_audit`/`run_checkpoint` govern the run. But **nothing
asks "is this plan allowed?"**. Concretely:

1. **Irreversible/external steps run unchecked.** A perfectly valid recipe that
   fans out `git(commit)`, `notify`, `terminal`, `python_sandbox` and `http_api`
   performs commits, external POSTs and shell execution with no confirmation
   gate. `effect_audit` *describes* that the plan becomes unsafe and where, but
   has no rule to enforce; `scope_guard` guards diff *files*, not plan *steps*.
   This is a direct break of VISION.md's "safe by default" rule.
2. **The permission decision is improvised each turn.** With the context rebuilt
   every turn, an agent re-decides "should I really run these steps?" by hand,
   inconsistently, and a small local model just runs the recipe (VISION.md lens
   #3 — every wasted token is paid on EVERY turn).
3. **No human-inspectable permit view.** A person stepping into the simulator
   sees a green `plan_validate` and a validated step list with no per-step
   `allowed / confirm required / denied / unknown` verdict or reason — the
   human-drivability rule fails exactly where a wrong click costs a side effect.

`plan_policy_gate` is a per-agent, tab-state **policy-enforcement gate** for
composed step lists: `set` a named policy (`{id?, deny_apps, require_confirm_apps,
allow_depts, max_external_effects, require_confirm_for_irreversible,
strict_unknown}`), `eval` a capped `workflow`/`plan_validate` step list (with an
optional `effect_audit` report and an optional `app_depts` map), classify each
step `allowed|confirm_required|denied|unknown` with a fixed reason and matched
rule, and emit capped rows, per-decision counts, a `permitted` flag, `denied`/
`confirm` id lists, and ready-to-paste `branch_gate` / `plan_validate` /
`effect_audit` / `change_scorecard` params. `list`/`get`/`forget`/`clear` manage
policies. Stdlib `json`/`re`, tab-state, no I/O, no execution, no new shared
helper. Distinct from `effect_audit` (descriptive classification, no policy),
`plan_validate` (param shape only), `scope_guard` (diff-file membership),
`branch_gate` (data-driven routing), `change_scorecard` (aggregates finished gate
flags) and `goal_gate` (final outcome scoring).

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "plan_policy_gate",
    "name": "Plan Policy Gate",
    "description": (
        "Per-agent policy-enforcement gate for composed step lists: set named "
        "policies (deny_apps, require_confirm_apps, allow_depts, "
        "max_external_effects, require_confirm_for_irreversible, strict_unknown) "
        "and eval a workflow/plan_validate step list (+ optional effect_audit "
        "report and app_depts map) into capped allowed/confirm_required/denied/"
        "unknown rows, a permitted flag, and ready-to-paste branch_gate / "
        "plan_validate / effect_audit / change_scorecard params. Stdlib, "
        "tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🚦",
    "parameters": [
        {"name": "op", "type": "string", "description": "set|eval|list|get|forget|clear (default eval).", "required": False, "default": "eval", "enum": ["set", "eval", "list", "get", "forget", "clear"]},
        {"name": "name", "type": "string", "description": "Policy name for set/get/forget; default policy is 'default'.", "required": False, "default": "default"},
        {"name": "policy", "type": "object", "description": "Policy object for op=set: {deny_apps?, require_confirm_apps?, allow_depts?, max_external_effects?, require_confirm_for_irreversible?, strict_unknown?}.", "required": False},
        {"name": "steps", "type": "list", "description": "Step list (or JSON string) of {label,app_id,params?,effect?,dept?} from workflow/plan_validate.", "required": False},
        {"name": "effects", "type": "list", "description": "Optional effect_audit rows [{label,effect}] refining per-step effect class.", "required": False},
        {"name": "app_depts", "type": "object", "description": "Optional {app_id: dept} map for allow_depts checks; unknown when absent.", "required": False},
        {"name": "use_default", "type": "boolean", "description": "Evaluate against the stored 'default' policy when name is omitted (default true).", "required": False, "default": True},
        {"name": "max_steps", "type": "integer", "description": "Max steps evaluated (1-60).", "required": False, "default": 30},
        {"name": "max_rows", "type": "integer", "description": "Max row/decision refs emitted (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per reason/id char cap (1-300).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op completed (a denied step is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "policy_id", "type": "string", "description": "Policy name used/affected.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{label,app_id,decision,rule,reason}] rows in step order.", "required": False},
        {"name": "counts", "type": "object", "description": "{allowed,confirm_required,denied,unknown} decision counts.", "required": False},
        {"name": "permitted", "type": "boolean", "description": "True when no step was denied (and no unknown when strict_unknown).", "required": True},
        {"name": "ready", "type": "boolean", "description": "True when permitted and there are no confirm_required or unknown steps.", "required": False},
        {"name": "denied", "type": "list", "description": "Capped labels/app_ids that were denied.", "required": False},
        {"name": "confirm", "type": "list", "description": "Capped labels/app_ids requiring confirmation.", "required": False},
        {"name": "branch_hint", "type": "string", "description": "Capped ready-to-paste branch_gate.eval context for routing on the decision.", "required": False},
        {"name": "plan_hint", "type": "string", "description": "Capped ready-to-paste plan_validate params for the same step list.", "required": False},
        {"name": "gate_hint", "type": "string", "description": "Capped ready-to-paste change_scorecard results JSON carrying plan_policy_gate.permitted.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when steps/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed steps/policy, bad op/caps, unknown policy.", "required": False},
    ],
    "config_schema": [
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Max steps evaluated (1-60).", "required": False, "default": 30},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max decision rows emitted (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per reason/id cap (1-300).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)

- Class `PlanPolicyGateHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`. No cross-app imports, no core edits, no file/shell/network
  I/O, no execution — it only *emits params* for other apps; it never opens or
  runs a step.
- **State:** named policies + last report live in this app's own tab via
  `_update_tabs` (tab-authoritative — no new module global, no #115 instance);
  `op=clear` resets. Harness keys trusted; caps via `ctx.get_app_config` (i.e.
  `_app_config_from`) with in-action fallback. `op=set` validates and stores a
  policy; `list`/`get`/`forget` inspect; `eval` needs a stored policy (default
  `default`).
- **Built-in risk table (documented, advisory, overridable by policy):** read-only
  (`fetch_url`, `web_search`, `html_to_text`, `feed_reader`, `pdf_reader`,
  `csv_table`, `read_from_file`, `list_directory`, `file_search`, `memory_search`,
  `code_grep`, `code_outline`); guarded write (`write_to_file`, `edit_file`,
  `patch_apply`, `sqlite_query`, `python_sandbox`, `git`, `terminal`);
  external effect (`notify`, `http_api`, `agent_mail`, `agent_chat`);
  irreversible (`git` commit, `terminal` shell, `python_sandbox` exec when the
  step's `params.confirm` is absent). A step's explicit `effect` or a matching
  `effects` row from `effect_audit` (`read_only`/`guarded_write`/
  `external_effect`/`irreversible`) refines the class; absence falls back to the
  table, never to a guessed allow.
- **Decision priority (fixed):** `deny_apps` → `allow_depts` (only when the step
  or `app_depts` supplies a dept; otherwise `unknown`) → `max_external_effects`
  budget → `require_confirm_apps` → `require_confirm_for_irreversible` +
  effect class → built-in risk table. First matching rule decides; `reason` is a
  capped fixed phrase ("matched deny_apps", "dept not in allow_depts",
  "external-effect budget exhausted", "irreversible step requires confirm", ...).
- **Flags:** `counts` per decision; `permitted = (counts.denied == 0 and
  (not strict_unknown or counts.unknown == 0))`;
  `ready = permitted and counts.confirm_required == 0 and counts.unknown == 0`.
  `denied`/`confirm` are capped id lists. A denied step is a valid `success=True`
  result (observe, don't assert).
- **Ready-to-paste next actions:** `branch_hint` = `branch_gate.eval` context with
  the decision fields; `plan_hint` = `plan_validate` params for the same steps;
  `gate_hint` = a `change_scorecard`-shaped `results` JSON with
  `{"plan_policy_gate":{"permitted":<bool>,"safe":<ready>}}`. Omit with a hint
  when there are no steps.
- **generate_interface:** `interface.build_interface` — header
  `[plan_policy_gate] (label)`,
  `Steps: <n>  Allowed: <a>  Confirm: <c>  Denied: <d>  Unknown: <u>  Permitted: <bool>`,
  capped `<decision> <label> <app_id> — <reason>` rows and a capped `Next:` line
  via `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"op":"set","name":"default","policy":{...}} then {"steps":[...]}`.
- **get_action_summary:** `plan_policy_gate: <op> -> steps=<n> denied=<d> permitted=<bool>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  network/file/shell I/O, no execution, no secrets; bounded steps/rows/chars;
  never mutates or runs another app. No new shared helper (reuses
  `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `plan_policy_gate`,
   `branch_gate`, `plan_validate`, `effect_audit`, `change_scorecard`.
2. `{"open_app":"plan_policy_gate","params":{}}` → READ header + "set/eval" hint.
3. `set` a default policy: `deny_apps=["git"]`, `require_confirm_apps=["notify"]`,
   `max_external_effects=1`, `require_confirm_for_irreversible=true`. READ the
   stored policy.
4. `eval` five steps: `web_search` (allowed), `notify` (confirm_required),
   `git` (denied), `python_sandbox` (confirm_required), `unknown_app` (unknown) →
   READ ranked `rows`, `counts`, `permitted=false`, `ready=false`, `denied` and
   `confirm` lists.
5. READ `branch_hint`, `plan_hint`, `gate_hint`; paste them into `branch_gate`,
   `plan_validate` and `change_scorecard` → READ accepted params / a
   `plan_policy_gate` fail row in the scorecard.
6. Effect path: attach `effects=[{label:..., effect:"irreversible"}]` from
   `effect_audit` → READ the step reclassified to `confirm_required` with the
   "irreversible step requires confirm" reason.
7. Dept path: `allow_depts=["net","media"]` with an `app_depts` map → READ a
   `dev` step as `denied` (dept not allowed) and a step with no dept info as
   `unknown`; `strict_unknown=true` → READ `permitted=false`.
8. Permit path: a plan of only `fetch_url`/`read_from_file` steps → READ
   `permitted=true`, `ready=true`, `counts.denied=0`.
9. Caps/edges/error: 12 steps with `max_steps=8`, `max_rows=6` → READ
   `truncated=true` and 6 rows; empty `steps`, malformed JSON, `{"op":"nope"}`,
   `get` of an unset policy → each READ a clean `success=False`;
   `forget`/`clear` → READ empty.
10. `{"list_tabs":true}` → confirm a single plan-policy-gate tab;
    `{"close_tab":"<id>"}` → close it.

## Owning dept: **media**

Rationale: it is compose-loop governance beside `effect_audit`, `plan_validate`,
`branch_gate` and `context_audit` — tab-state, stdlib, no I/O, no execution, no
new shared helper, and it emits params only. Queue rank: **first in the media
queue** — media carries a deep backlog (`rollback_plan`, `contract_diff`,
`param_bridge`, `plan_dryrun`, ...) and every one of those apps assumes the plan
is *allowed*: `effect_audit` records where a run becomes unsafe but has no rule
to deny it, so a composed plan can commit, POST and shell out with no
confirmation. This cheap policy layer is the safety precondition they lack. It
does not overlap `effect_audit` (descriptive classification, no policy),
`plan_validate` (param shape), `scope_guard` (diff-file membership),
`branch_gate` (data-driven routing), `change_scorecard` (aggregates finished gate
flags) or `goal_gate` (final outcome scoring). Proposed by ideate 2026-11-18.
