# Proposal: `launch_gate` (media)

Status: accepted by gate (2026-11-19) — queued in `queues/media.md`; not built yet. Queue rank: second among the genuinely unbuilt media entries (behind `value_provenance`). See `proposals/README.md`.

## Purpose (the weakness)

"Composing existing apps" is the harness's hardest loop, and media owns its
deepest pre-flight stack: `plan_validate` (step shape), `step_orderer` (order),
`plan_dryrun` (data flow), `plan_readiness` (input binding), `plan_policy_gate`
(policy), `effect_audit` (side effects), `value_provenance` (value trust) and
the pending `run_budget` (spend). Each emits **its own** verdict. What is
missing is the single "should I launch this plan?" decision:

1. **The go/no-go join is re-derived by eye every turn.** To decide whether a
   workflow is safe to launch, an agent must open five to seven tabs and
   mentally combine "valid + ordered + bound + dry_ok + permitted + reversible
   + trustworthy + within budget" on every context rebuild (VISION.md lens
   #3). Under token pressure it launches on "most look fine" and leaves
   partial staged tabs at step 4.
2. **A single red verdict is lost in the noise.** One `plan_policy_gate` denied
   step or one `value_provenance` untrusted origin is enough to make a launch
   unsafe, but there is no app that lifts it into a blocking reason list with
   the owning step named.
3. **Absence is treated as a pass.** If the agent skipped `plan_readiness` or
   `effect_audit`, every existing gate stays silent — a missing report is
   indistinguishable from a clean one.
4. **The final verifier is post-run.** `goal_gate` scores the *outcome*;
   `plan_validate`/`plan_dryrun`/`plan_readiness`/`plan_policy_gate` each judge
   one dimension; `branch_gate` routes one step. Nothing produces a single,
   human-inspectable pre-launch decision with a ready-to-paste `workflow`
   params sketch when the plan is genuinely ready.

`launch_gate` is a deterministic, offline, tab-state **pre-launch verdict
joiner** for composed runs. From a capped step list plus optional report
objects (`plan_readiness`, `plan_dryrun`, `plan_policy_gate`, `effect_audit`,
`value_provenance`, `run_budget`, `plan_validate`, `step_orderer`), it normalizes
each report into a fixed `pass|warn|block|missing|unknown` verdict, aggregates
them into one `go|conditional|no-go` decision with `blocking`/`warnings`/
`missing` reason lists (each naming the owning step/app), per-verdict counts
and a `ready` flag, and emits ready-to-paste `workflow` / `task_board` /
`handoff_card` / `edit_plan` / `plan_validate` / `goal_gate.capture` / `notify`
handoffs. Stdlib `json`/`re`/`collections`, tab-state, no I/O/execution —
reports are data only. No new shared helper.

Distinct from `plan_readiness` (input binding only), `plan_dryrun` (data-flow
rehearsal only), `plan_policy_gate` (policy only), `effect_audit` (side-effect
classification only), `value_provenance` (value trust only), `run_budget`
(spend ledger, unbuilt), `plan_validate` (shape only), `step_orderer` (order
only), `branch_gate` (per-step routing), `goal_gate` (post-run outcome scoring)
and `change_scorecard` (finished dev gate flags). Emits params only.

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "launch_gate",
    "name": "Launch Gate",
    "description": (
        "Deterministic offline pre-launch verdict joiner for composed runs: "
        "normalize readiness / dryrun / policy / effect / provenance / budget "
        "reports into one go|conditional|no-go decision with blocking reasons "
        "and ready-to-paste workflow / task_board / edit_plan / goal_gate / "
        "notify handoffs. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🚦",
    "parameters": [
        {"name": "op", "type": "string", "description": "eval|list|clear (default eval).", "required": False, "default": "eval", "enum": ["eval", "list", "clear"]},
        {"name": "name", "type": "string", "description": "Named launch decision (default 'default').", "required": False, "default": "default"},
        {"name": "steps_json", "type": "string", "description": "JSON list of {label,app_id?,params?} plan steps (workflow/plan_validate shape); JSON string accepted.", "required": False, "default": "[]"},
        {"name": "reports_json", "type": "string", "description": "JSON object {app_id: report} of gate reports; each report may also be a JSON string.", "required": False, "default": "{}"},
        {"name": "strict", "type": "boolean", "description": "When true, a missing required report blocks launch (default true).", "required": False, "default": True},
        {"name": "allow_conditional", "type": "boolean", "description": "When true, warnings yield conditional rather than no-go (default true).", "required": False, "default": True},
        {"name": "max_steps", "type": "integer", "description": "Max plan steps considered, 1-40 (default 20).", "required": False, "default": 20},
        {"name": "max_reasons", "type": "integer", "description": "Max blocking/warning/missing rows, 1-40 (default 12).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "description": "Per reason/hint char cap, 1-500 (default 200).", "required": False, "default": 200},
        {"name": "agent_id", "type": "string", "description": "State owner (trusted harness id injected by the runner).", "required": False, "default": ""},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the last decision; wins over tab state when supplied.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (a no-go decision is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Launch decision used/affected.", "required": False},
        {"name": "verdict", "type": "string", "description": "go|conditional|no-go.", "required": False},
        {"name": "ready", "type": "boolean", "description": "True only for verdict=go (safe to paste into workflow).", "required": False},
        {"name": "step_count", "type": "integer", "description": "Plan steps considered.", "required": False},
        {"name": "report_count", "type": "integer", "description": "Reports found in reports_json.", "required": False},
        {"name": "verdict_counts", "type": "object", "description": "Counts by fixed verdict {pass,warn,block,missing,unknown} (zeros included).", "required": False},
        {"name": "blocking", "type": "list", "description": "Capped [{app_id,step,reason}] rows that force no-go.", "required": False},
        {"name": "warnings", "type": "list", "description": "Capped [{app_id,step,reason}] rows that force conditional.", "required": False},
        {"name": "missing", "type": "list", "description": "Capped [{app_id,reason}] rows for absent required reports.", "required": False},
        {"name": "report", "type": "string", "description": "Capped tab-readable decision summary with verdict and reason lines.", "required": False},
        {"name": "workflow_hint", "type": "string", "description": "Ready-to-paste workflow params — populated only when verdict=go.", "required": False},
        {"name": "task_hint", "type": "string", "description": "Ready-to-paste task_board.add params for blocking/warning follow-ups.", "required": False},
        {"name": "capture_hint", "type": "string", "description": "Ready-to-paste handoff_card.capture params for the decision.", "required": False},
        {"name": "repair_hint", "type": "string", "description": "Ready-to-paste edit_plan / plan_validate params to fix a blocking step.", "required": False},
        {"name": "goal_hint", "type": "string", "description": "Ready-to-paste goal_gate.capture params seeding launch criteria from this decision.", "required": False},
        {"name": "notify_hint", "type": "string", "description": "Ready-to-paste notify params for a no-go/conditional decision.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when steps/reports/reasons/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed steps/reports JSON, bad caps or unknown op.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that evaluated the decision (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped last decision; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "strict", "type": "boolean", "label": "Strict", "description": "Missing required reports block launch.", "required": False, "default": True},
        {"name": "allow_conditional", "type": "boolean", "label": "Allow Conditional", "description": "Warnings yield conditional instead of no-go.", "required": False, "default": True},
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Maximum plan steps considered (1-40).", "required": False, "default": 20},
        {"name": "max_reasons", "type": "integer", "label": "Max Reasons", "description": "Maximum reason rows per list (1-40).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per reason/hint char cap (1-500).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)

- Class `LaunchGateHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`/`collections`. No cross-app imports, no core edits, no
  filesystem/network/shell I/O, no execution — reports are data only.
- **State:** named decisions + the last verdict live in this app's own tab via
  `_update_tabs` (tab-authoritative — no module global, no #115 instance, same
  pattern as `plan_readiness`/`value_provenance`); `state_json` is an explicit
  seed/transplant for self-tab read-back. `list` re-reads via the injected
  context, `clear` resets. Harness keys trusted; caps/flags via
  `ctx.get_app_config` (`_app_config_from`) with in-action fallback.
- **Decode:** `steps_json` accepts a JSON string or decoded list; `reports_json`
  accepts a JSON object or JSON string, each value a decoded object or JSON
  string. A wrapped `plan_readiness`/`plan_dryrun`/`plan_policy_gate`/
  `effect_audit`/`value_provenance`/`run_budget`/`plan_validate` result is also
  accepted (scrape its own fields). Control chars scrubbed, strings char-capped;
  a step with no `label` is skipped to an `unresolved` note.
- **Required reports (fixed):** `plan_validate`, `plan_readiness`,
  `plan_dryrun`, `plan_policy_gate`, `effect_audit`. `value_provenance` and
  `run_budget` are optional (the latter is an unbuilt proposal — absence is
  never treated as a pass *for a required report*, but is ignored when it is
  an optional one). A required app_id absent from `reports_json` → verdict
  `missing`; a present but undecodable report → `unknown` (never a pass).
- **Normalization (fixed, per app_id, first matching rule wins):** `pass` when
  `{valid|ready|dry_ok|permitted|reversible|trustworthy|within_budget}` is
  true and no deny/block list is non-empty; `block` when
  `{denied|blocked|unbound|point_of_no_return_without_undo|untrusted}` is
  non-empty or the report carries `verdict=deny|no-go|false`; `warn` when
  `{warning|warnings|confirm_required|conditional|manual_steps|unverified}`
  is non-empty; `unknown` otherwise. Each reason carries the owning `app_id`
  and the matching step `label` when the report names one.
- **Aggregation (fixed precedence):** any `block` → `no-go`; else any `missing`
  and `strict=true` → `no-go`; else any `warn` → `conditional` when
  `allow_conditional=true`, else `no-go`; else all `pass` → `go`. `ready =
  (verdict == "go")`. `verdict_counts` always includes all five keys (zeros
  included). `workflow_hint` is populated **only** for `go` — no conditional
  or no-go plan can be pasted into `workflow`. Absence of a report is never a
  pass; a `warn` is never silently promoted.
- **Handoffs:** `task_hint` lists blocking/warning follow-ups;
  `capture_hint` stores the decision in `handoff_card`; `repair_hint` sends a
  blocked step to `edit_plan`/`plan_validate`; `goal_hint` seeds
  `goal_gate.capture` with the launch criteria; `notify_hint` announces a
  no-go/conditional. All ready-to-paste params — never an executed app or a
  rewritten plan.
- **generate_interface:** `interface.build_interface` — header
  `[launch_gate] (label)`, line
  `Verdict: <verdict>  Ready: <bool>  Steps: <n>  Block: <b>  Warn: <w>  Missing: <m>`,
  capped `BLOCK <app_id@step> <reason>` / `WARN ...` / `MISS <app_id>` rows and
  a capped `Next:` line via `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"steps_json":[{label,app_id?},...],"reports_json":{...}}`.
- **get_action_summary:**
  `launch_gate: <op> -> verdict=<verdict> ready=<bool> block=<b> warn=<w>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, stdlib,
  no network/file/shell I/O, no execution, no secrets; bounded steps/reports/
  reasons/chars; never mutates or runs another app, never launches a workflow
  itself, never asserts a plan is safe without a supplied pass report. No new
  shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `launch_gate`,
   `workflow`, `plan_validate`, `plan_readiness`, `plan_dryrun`,
   `plan_policy_gate`, `effect_audit`, `value_provenance`, `run_budget`,
   `task_board`, `handoff_card`, `edit_plan`, `goal_gate`, `notify`.
2. `{"open_app":"launch_gate","params":{}}` → READ header + "provide steps_json
   and reports_json" hint.
3. `eval` a 4-step plan with all five required reports carrying
   `valid=true/ready=true/dry_ok=true/permitted=true/reversible=true` and no
   deny/block lists → READ `verdict=go`, `ready=true`,
   `blocking=[]`, a non-empty `workflow_hint`; paste it into `workflow` → READ
   accepted (staged tabs opened).
4. Flip `plan_policy_gate` to `{denied:["s3"]}` → re-`eval` → READ
   `verdict=no-go`, `ready=false`, a `blocking` row naming `s3`, empty
   `workflow_hint`, and a non-empty `repair_hint`; paste into `edit_plan` →
   READ accepted.
5. Remove the `plan_readiness` report with `strict=true` → READ a `missing`
   row and `verdict=no-go`; re-run with `strict=false` → READ
   `verdict=conditional`, still no `workflow_hint`, with a `task_hint`.
6. Restore readiness but set `effect_audit.point_of_no_return` with
   `manual_steps` → READ `warnings` naming the manual step and
   `verdict=conditional`; with `allow_conditional=false` → READ `no-go`.
7. Add a `value_provenance` report with `trustworthy=false` / an `untrusted`
   field → READ it normalized to `block` and named in `blocking`; with
   `trustworthy=true` → READ the block gone. Omit optional `run_budget` →
   READ no missing row for it.
8. Paste `capture_hint` into `handoff_card.capture`, `goal_hint` into
   `goal_gate.capture`, `notify_hint` into `notify` → READ each accepted.
9. Edge/error: malformed `steps_json`/`reports_json`, an undecodable report
   (`unknown`, never a pass), bad caps, unknown op → each READ a clean
   `success=False`; many steps/reports/long reasons + `max_steps=1`,
   `max_reasons=1`, `max_chars=6` → READ `truncated=true`.
10. `eval`, `list` → READ the decision re-read from the tab; close all tabs,
    `eval` with a `state_json` seed → READ the same verdict (offline parity);
    `clear` → READ empty; `{"list_tabs":true}` → confirm a single launch_gate
    tab; `{"close_tab":"<id>"}` → close it.

## Owning dept: **media**

Rationale: it is the missing *single go/no-go join* of the compose loop, beside
the pre-flight apps media already owns — per-agent tab-state, deterministic,
stdlib, no I/O, no execution, no new shared helper, emits params only. Queue
rank: **second among the genuinely unbuilt media entries**, directly behind
`value_provenance` (first): value_provenance supplies the trust signal this
consumes, and both precede any new composer app because a plan must be proven
safe to launch before more composing machinery is added. It does not overlap
`plan_readiness`/`plan_dryrun`/`plan_policy_gate`/`effect_audit` (one dimension
each), `value_provenance` (value trust), `run_budget` (spend ledger),
`plan_validate` (shape), `step_orderer` (order), `branch_gate` (step routing),
`goal_gate` (post-run outcome) or `change_scorecard` (finished dev gates).
Proposed by ideate 2026-11-19.
