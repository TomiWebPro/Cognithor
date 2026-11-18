# MERGE SPEC — `run_control` cluster

Status: proposed (merge plan only — NO code edits, NO new apps built).
Scope: 25 apps + 2 queued proposals folded as modes.

## 1. Overlap table

All refs are `apps/<id>/manifest.py` + `apps/<id>/handler.py` (header
docstrings confirm the behavior).

| Apps (overlap group) | Duplicated behavior | File refs |
|---|---|---|
| run_log (queued, unbuilt), run_checkpoint, step_memo | Three answers to "don't redo this": an append-only step trace (`start/record/finish/report`), a completed-ids resume ledger (`save/list/resume` diffing completed vs current steps), and a `(app_id, canonical params)` → result-field snapshot store with hit/miss accounting. Resume-by-id and reuse-by-value are two lookups over one run memory | `proposals/run_log/SPEC.md`, `apps/run_checkpoint/manifest.py`, `apps/step_memo/manifest.py` |
| run_budget (queued, unbuilt), failure_recovery, effect_audit, rollback_plan | One "what now after failure/spend" decision split four ways: spend ledger (`define/charge/observe`, `within_budget`/`halt`), retry policy (`decide` → retry/fallback/skip/abort), replay-safety classes (`read_only/guarded_write/external_effect/irreversible` + point of no return), compensation order (`fail_at` + undo steps). Recovery consumes budget + effect classes today via pasted shapes — four tabs for one call | `proposals/run_budget/SPEC.md`, `apps/failure_recovery/manifest.py`, `apps/effect_audit/manifest.py`, `apps/rollback_plan/manifest.py` |
| plan_drift, criterion_trace, replan, run_report | A linear diagnose pipeline currently four apps: plan-vs-actual adherence (`matched/out_of_order/skipped/added` + `adherence`), criterion→failing-step ownership (`satisfied/partial/unsatisfied/unknown` + `redo_queue`), fresh remaining-steps plan (`remaining_steps` + replacements + gaps), retrospective verdict (`delivered/partial/failed/unknown` + gaps + cost). Drift → ownership → new plan → verdict is one workflow | `apps/plan_drift/manifest.py`, `apps/criterion_trace/manifest.py`, `apps/replan/manifest.py`, `apps/run_report/manifest.py` |
| step_check, contract_diff | Both judge one observed result against an expected shape: required/forbidden/non-empty keys + type/rules with `passed` vs baseline-vs-observed added/removed/retyped/renamed with `breaking`. Live-contract check and shape-drift check are the same comparison run at different times | `apps/step_check/manifest.py`, `apps/contract_diff/manifest.py` |
| branch_gate, branch_merge, loop_control | The if/else, join, and for/while of one control surface over the same condition vocabulary (`eq/ne/contains/gt/lt/exists`): `eval` → first matching branch's `{app_id, params}`; reconcile branch values by `all_agree/majority/first_success/...`; `start/step` until stop condition or cap. Route → repeat → reconcile is one loop construct | `apps/branch_gate/manifest.py`, `apps/branch_merge/manifest.py`, `apps/loop_control/manifest.py` |
| param_bridge, contract_ledger, contract_diff, value_provenance | Four lenses on one value pipeline: coerce an output object into next params (`mapping_json` + `valid`), record observed `{accepts, produces}` shapes (`observe/suggest`), diff baseline vs observed (`breaking` + `compatible_score`), trace field lineage/taint (`record/trace` + `trustworthy`). Map → record → diff → trace is one data story | `apps/param_bridge/manifest.py`, `apps/contract_ledger/manifest.py`, `apps/contract_diff/manifest.py`, `apps/value_provenance/manifest.py` |
| goal_decompose, capability_match, recipe_match, recipe_capture, task_board | The front-end planning chain currently five apps: goal → sub-goals + criteria (`goal_decompose`, goal_gate vocabulary), goal → app shortlist (`capability_match`, token overlap + dept-phased skeleton), goal → saved-recipe rank (`recipe_match`), run → reusable recipe (`recipe_capture`, tokenizes params to `{{label.field}}`), checklist with progress (`task_board`). Decompose → select → match → capture → track is one planning loop | `apps/goal_decompose/manifest.py`, `apps/capability_match/manifest.py`, `apps/recipe_match/manifest.py`, `apps/recipe_capture/manifest.py`, `apps/task_board/manifest.py` |
| all 25 | Every app emits its own run-health verdict under a different name (`ok/fail/skip`, `done`, `ready`, `trustworthy`, `within_budget/halted`, `delivered/partial/failed`, `breaking`, `passed`, `drifted`, `clean`). No two flags are comparable, so the agent re-derives "is this run healthy" from a pile of tabs every turn | all `apps/<id>/manifest.py` outputs + both queued SPECs |
| run_log, run_budget (queued, `proposals/run_log/SPEC.md`, `proposals/run_budget/SPEC.md`) | Both accepted 2026-11-17, queued, NOT built. The trace ledger and the spend ledger the whole cluster pastes shapes from — folded as modes, never built standalone | `proposals/run_log/SPEC.md`, `proposals/run_budget/SPEC.md` |

## 2. Survivor design — one app: `run_control` (new)

New `apps/run_control/` dir (`manifest.py` + `handler.py`). The `mode`
param selects the lens; every mode keeps its current input/output contract
(params/outputs below are the union of the existing manifests, namespaced
per mode where they clash). Extension-only: imports
`core.app.app_manager.AppHandler` + `apps/_lib.*` only; stdlib
`json/re/collections/hashlib`; no execution, no writes outside own tab,
no network. Per-run/per-goal ledgers are tab-state (the `run_checkpoint` /
`run_log` / `failure_recovery` pattern); `state_json` seeds/transplants for
the offline path. Stateless diagnostic lenses (`drift`, `diagnose`,
`shape`-diff, `capture`, `match`, `select`, `decompose`) take explicit JSON
and emit params only.

### 2.1 Enriched manifest sketch

```python
MANIFEST = {
    "app_id": "run_control",
    "name": "Run Control",
    "description": (
        "Unified mid/post-run governor for composed runs: one mode param "
        "selects trace/budget/checkpoint/memo/check/drift/diagnose/replan/"
        "report/recover/safety/undo/route/merge/repeat/bridge/shape/lineage/"
        "capture/match/select/decompose/plan lenses over a run; every lens "
        "emits capped rows, a boolean gate flag and ready-to-paste next-app "
        "params. Stdlib, tab-state, no I/O."
    ),
    "parameters": [
        {"name": "mode", "type": "string", "required": True, "enum": [
            "trace", "budget", "checkpoint", "memo", "check", "drift",
            "diagnose", "replan", "report", "recover", "safety", "undo",
            "route", "merge", "repeat", "bridge", "shape", "lineage",
            "capture", "match", "select", "decompose", "plan"]},
        # shared transport (all modes)
        {"name": "op", "type": "string", "default": "run"},
        {"name": "run_id", "type": "string", "default": "default"},
        {"name": "name", "type": "string", "default": "default"},
        {"name": "state_json", "type": "string", "default": ""},
        {"name": "max_rows", "type": "integer", "default": 20},
        {"name": "max_chars", "type": "integer", "default": 300},
        {"name": "timeout_seconds", "type": "integer", "default": 5},
        {"name": "agent_id", "type": "string", "default": ""},
        # run-memory: trace (run_log) / checkpoint / memo
        {"name": "goal", "type": "string", "default": ""},
        {"name": "steps_json", "type": "string", "default": "[]"},
        {"name": "completed_json", "type": "string", "default": "[]"},
        {"name": "step", "type": "string", "default": ""},
        {"name": "app_id", "type": "string", "default": ""},
        {"name": "status", "type": "string", "default": ""},
        {"name": "summary", "type": "string", "default": ""},
        {"name": "params", "type": "object"},
        {"name": "result", "type": "object"},
        {"name": "fields", "type": "list"},
        # governance: budget / recover / safety / undo
        {"name": "limits", "type": "object"},
        {"name": "charge", "type": "object"},
        {"name": "policy", "type": "object"},
        {"name": "attempt", "type": "integer"},
        {"name": "error_kind", "type": "string", "default": ""},
        {"name": "effect_table", "type": "object"},
        {"name": "undo_table", "type": "object"},
        {"name": "fail_at", "type": "string", "default": ""},
        # diagnose: drift / diagnose / replan / report / check
        {"name": "plan_json", "type": "string", "default": "[]"},
        {"name": "actual_json", "type": "string", "default": "[]"},
        {"name": "goal_json", "type": "string", "default": "{}"},
        {"name": "trace_json", "type": "string", "default": "{}"},
        {"name": "checks_json", "type": "string", "default": "[]"},
        {"name": "expect_json", "type": "string", "default": "{}"},
        {"name": "criteria_status", "type": "string", "default": ""},
        {"name": "catalog", "type": "string", "default": ""},
        # control: route / merge / repeat
        {"name": "conditions", "type": "list"},
        {"name": "branches", "type": "list"},
        {"name": "context", "type": "object"},
        {"name": "strategy", "type": "string", "default": "all_agree"},
        {"name": "loop", "type": "object"},
        # data: bridge / shape / lineage
        {"name": "source_json", "type": "string", "default": "{}"},
        {"name": "mapping_json", "type": "string", "default": "{}"},
        {"name": "baseline_json", "type": "string", "default": "{}"},
        {"name": "observed_json", "type": "string", "default": "{}"},
        {"name": "edges_json", "type": "string", "default": "[]"},
        {"name": "target_fields", "type": "list"},
        # planning: capture / match / select / decompose / plan
        {"name": "recipes", "type": "string", "default": "[]"},
        {"name": "catalog_json", "type": "string", "default": "[]"},
        {"name": "task", "type": "string", "default": ""},
        {"name": "tasks", "type": "list"},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "required": True},
        {"name": "mode", "type": "string"},
        {"name": "healthy", "type": "boolean"},
        {"name": "verdict", "type": "string"},
        {"name": "counts", "type": "object"},
        {"name": "rows", "type": "list"},
        {"name": "redo_queue", "type": "list"},
        {"name": "remaining_steps", "type": "string"},
        {"name": "report", "type": "string"},
        {"name": "next_params", "type": "string"},
        {"name": "merged_json", "type": "string"},
        {"name": "resolved_params", "type": "string"},
        {"name": "trustworthy", "type": "boolean"},
        {"name": "within_budget", "type": "boolean"},
        {"name": "halted", "type": "boolean"},
        {"name": "truncated", "type": "boolean"},
        {"name": "error", "type": "string"},
    ],
}
```

### 2.2 Per-mode user-visible capability (why not just a handoff sketch)

| Mode (folds) | Thing the agent could NOT do before |
|---|---|
| `trace` (run_log) | Get the ordered step→status→summary story of a run with a failure list — "what happened?" is read, not reconstructed from partial tabs |
| `budget` (run_budget) | Get used/limit/remaining per resource with a `halt` signal — spend across a whole run is governed instead of burning until the context floods |
| `checkpoint` (run_checkpoint) | Get the first uncompleted step as paste-ready params after an interruption — a halted run resumes instead of restarting from step 1 |
| `memo` (step_memo) | Get a cached result-field snapshot for identical `(app, params)` with hit/miss accounting — repeat steps return values instead of re-running |
| `check` (step_check) | Get a pass/fail verdict on one live step result (required/forbidden/non-empty keys, types, rules) — a bad result is caught before the next step consumes it |
| `drift` (plan_drift) | Get plan-vs-actual adherence (`matched/out_of_order/skipped/added` + `first_divergence`) — a run that "succeeded" by skipping steps is reported as drifted |
| `diagnose` (criterion_trace) | Get each unmet criterion's owning step plus an ordered `redo_queue` — a failed run yields the exact repair steps instead of a full replay |
| `replan` (replan) | Get a fresh remaining-steps plan keeping completed work and replacing failed steps — the remainder is written from the goal, not improvised |
| `report` (run_report) | Get the human-readable retrospective (verdict, trust, gaps, cost) with repair/recipe handoffs — a run ends in one verdict, not a pile of tabs |
| `recover` (failure_recovery) | Get retry/fallback/skip/abort for a failed step with backoff and ready params — recovery follows a recorded policy instead of an improvised retry |
| `safety` (effect_audit) | Get per-step `read_only/guarded_write/external_effect/irreversible` classes with the point of no return — replay/resume stops duplicating side effects |
| `undo` (rollback_plan) | Get the ordered compensation steps for a step list with a `fail_at` anchor — undo is computed, not guessed |
| `route` (branch_gate) | Get the first matching branch's `{app_id, params}` for live data — recipes branch on values instead of running linear |
| `merge` (branch_merge) | Get conflicting branch values reconciled to one map with a conflict audit trail — the last writer no longer wins silently |
| `repeat` (loop_control) | Get the next pass's params with the iteration bound in, or `done` — retry/iterate over produced data instead of hand-unrolling |
| `bridge` (param_bridge) | Get a nested output object mapped into the next app's params with coercion, defaults and a `valid` flag — mis-shaped handoffs fail at the bridge, not mid-run |
| `shape` (contract_ledger + contract_diff) | Get observed I/O shapes recorded AND baseline-vs-observed drift flagged (`breaking` + score) — a dropped/retyped key is caught before `{{label.field}}` tokens break |
| `lineage` (value_provenance) | Get each delivered field traced to its origin with unbound/stale/untrusted flags and a `trustworthy` verdict — a tainted value no longer ships as confidently as a verified one |
| `capture` (recipe_capture) | Get a successful run turned into a `recipe_book`-shaped step list with `{{label.field}}` tokenization — a proven run becomes reusable without re-authoring |
| `match` (recipe_match) | Get saved recipes ranked against a goal with reasons and gaps — the fitting recipe is found instead of rebuilt from scratch |
| `select` (capability_match) | Get the app catalog shortlisted to a goal with a dept-phased step skeleton — the plan starts from existing apps instead of memory |
| `decompose` (goal_decompose) | Get a free-text goal compiled to ordered sub-goals + measurable criteria in gate vocabulary — "done" is defined before anything runs |
| `plan` (task_board) | Get the checklist with live progress (add/done/remove/clear) — completion is tracked in one place |

`shape` merges two apps deliberately: `contract_ledger` (`observe/list/get/
suggest`) and `contract_diff` (`compare`) are record vs compare over the
identical `{accepts, produces}` row — one mode with `op ∈ {observe, list,
get, diff, suggest}`.

## 3. Deletion / fold list (KEEP vs FOLD per app)

KEEP as-is (do not merge — primitives the survivor pastes to / reads from):
- `apps/workflow/` — KEEP. The only executor; survivor emits sketches to it,
  never executes. (Out of scope of both clusters.)
- `apps/handoff_card/` — KEEP. `capture/get/list/bind/remove/clear`
  implemented (`apps/handoff_card/handler.py`: `bind` op); the stateful
  named-value store + flat `bind` is the primitive every mode's hints paste
  to. Survivor modes accept card names as inputs and emit
  `handoff_card.capture` sketches, but never reimplement named-value
  storage. (`param_bridge`'s typed coercion mapping folds as `bridge` mode —
  distinct from flat `bind` per its own SPEC.)
- `apps/recipe_book/` — KEEP (out of scope; storage only). `capture`/`match`
  modes emit `recipe_book.save` sketches to it.
- `apps/stage_digest/`, `apps/data_join/` — KEEP (out of scope; snapshot and
  row-set join primitives the survivor consumes shapes from, never
  reimplements).

FOLD — delete these 22 app dirs on implementation (handler + manifest each):
`apps/run_checkpoint/`, `apps/run_report/`, `apps/step_check/`,
`apps/step_memo/`, `apps/plan_drift/`, `apps/replan/`,
`apps/rollback_plan/`, `apps/effect_audit/`, `apps/failure_recovery/`,
`apps/loop_control/`, `apps/branch_gate/`, `apps/branch_merge/`,
`apps/param_bridge/`, `apps/contract_ledger/`, `apps/contract_diff/`,
`apps/criterion_trace/`, `apps/value_provenance/`,
`apps/recipe_capture/`, `apps/recipe_match/`, `apps/task_board/`,
`apps/goal_decompose/`, `apps/capability_match/`.
(`run_log` / `run_budget` have no dirs — queued proposals, see §4.)
Single survivor: `apps/run_control/` (`manifest.py` + `handler.py` per §2).

## 4. Migration notes

- Mark `proposals/run_log/SPEC.md` **superseded-by-merge**: fold its
  manifest sketch (`start|record|finish|report|list|clear`, idempotent
  re-record, failure list) into `run_control` `trace` mode. NEVER build
  `run_log` as a separate app. Remove its entries from `queues/media.md`
  and `BATCH-QUEUE.md` (ideate/gate action at implementation time).
- Mark `proposals/run_budget/SPEC.md` **superseded-by-merge**: fold its
  sketch (`define|charge|observe|report|list|clear`, idempotent charge,
  `within_budget`/`halt`) into `run_control` `budget` mode. NEVER build
  `run_budget` as a separate app. Remove its queue entries likewise.
- `queues/media.md` still lists `value_provenance` as "[ ] genuinely
  unbuilt", but `apps/value_provenance/` exists (built `d69b6de`,
  manifest + handler parse). Treat the queue line as stale: flip to `[x]`
  at implementation time, then delete the dir on merge. Its `record/trace`
  contract becomes `lineage` mode unchanged.
- `goal_gate` shapes consumed here (`criterion_trace` links,
  `run_report` criteria, `replan` gaps) re-point at `plan_validate`
  `outcome`-mode snapshots (see `proposals/merge/preflight.md` §4); the
  criterion condition vocabulary is unchanged.
- `plan_policy_gate` (preflight `policy` mode) consumes `run_control`
  `safety`-mode shapes (fixed effect classes + point of no return);
  `preflight` `join` mode consumes `safety`/`budget`/`lineage` report
  shapes. No classifier is duplicated across survivors.
- `loop_control`/`branch_gate` live-tab reads (allowlisted `_lib/tabs.py`
  or explicit `context`) become `repeat`/`route`-mode `context` inputs;
  semantics unchanged.
- No `_lib` changes in this SPEC; if the implementer finds duplicated
  token-overlap / verdict-normalize code across modes, file
  `proposals/_lib-requests.md` (gate owns `_lib`).

## 5. Simulator checks (run at implementation time, agent.md binding)

Observe, don't assert — one smoke per bullet via `tests/sim_observe.py`
semantics (open → execute → READ full context):
1. Manifest parses (`check_manifest` clean); interface renders ≤50 lines.
2. One smoke per mode (23): `trace` start→record(fail)→report (failure
   named); `budget` define→charge-over-limit (`halted`, reason);
   `checkpoint` save→resume (first uncompleted step as params);
   `memo` put→get (reuse hit, no re-run); `check` on a result missing a
   required key (`passed=false`, key named); `drift` on a skipped step
   (`drifted`, `first_divergence`); `diagnose` on an unmet criterion
   (`redo_queue` names the step); `replan` on a failed step (remaining
   plan keeps completed work); `report` on a mixed run (verdict + gaps);
   `recover` on a failed attempt (fallback params + backoff);
   `safety` on an irreversible step (point of no return named);
   `undo` on a committed step list (ordered compensation);
   `route` on a matching condition (branch params emitted);
   `merge` on conflicting branch values (audit trail, one map);
   `repeat` to stop condition (`done`, iteration bound in);
   `bridge` on a nested output (coerced params + `valid`);
   `shape` observe→diff on a dropped key (`breaking=true`);
   `lineage` trace on an untrusted origin (`trustworthy=false`);
   `capture` on a run report (recipe steps with `{{refs}}`);
   `match` on a goal (ranked recipe with reason);
   `select` on a goal (shortlist + skeleton);
   `decompose` on a goal (sub-goals + measurable criteria);
   `plan` add→done (progress view updates).
3. Handoff paste proof: paste `diagnose`-mode `redo_queue` step params
   into the named app; paste `replan` `remaining_steps` into
   `plan_validate` `shape` mode; both must `success=True`. Paste one
   `capture`-mode recipe into `recipe_book.save`; must persist.
4. KEEP-proof: `handoff_card.capture` → `run_control` `bridge`/`route`
   by card name round-trips without the survivor storing the value;
   `workflow` fan-out from a `replan` sketch fans out (survivor never
   executes).
5. Caps proof: oversized inputs set `truncated=true` in every mode; empty
   run_id/goal/steps is a clean error, never an empty pass.
6. Drift proof: simulator `_dispatch` accepts exactly what production
   `AgentRunner` accepts for the new manifest (agent.md §3 binding).
