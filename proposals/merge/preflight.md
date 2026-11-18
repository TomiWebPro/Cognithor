# MERGE SPEC — `preflight` cluster

Status: proposed (merge plan only — NO code edits, NO new apps built).
Scope: 8 live apps + 1 queued proposal folded as a mode.

## 1. Overlap table

All refs are `apps/<id>/manifest.py` + `apps/<id>/handler.py` (header
docstrings confirm the behavior).

| Apps (overlap group) | Duplicated behavior | File refs |
|---|---|---|
| plan_validate, step_orderer, parallel_planner | Same front end three times: parse one `{app_id, tab_label?, params?}` step list, extract the same `{{label.field}}` consumption tokens, build the same producer→consumer edge set. `plan_validate` flags unbound refs (`apps/plan_validate/handler.py` `_REF_RE`), `step_orderer` topologically sorts them (`apps/step_orderer/handler.py` heapq topo), `parallel_planner` assigns Kahn levels over them. One graph parsed by three apps | `apps/plan_validate/manifest.py` (`steps`, `strict`), `apps/step_orderer/manifest.py` (`steps`, `produces`, `seed_fields`), `apps/parallel_planner/manifest.py` (`steps`, `produces`) |
| step_orderer, parallel_planner | Both emit order-fix verdicts over the identical edge set: `ordered_steps` + `moves`/`unresolved`/`cycles` + `ready` vs `waves` + `serialized`/`unresolved`/`cycles` + `ready`. A total order and a level assignment are two views of one sort, not two capabilities | `apps/step_orderer/manifest.py`, `apps/parallel_planner/manifest.py` |
| plan_readiness, plan_dryrun | Same walk twice: resolve every required step input before launch. `plan_readiness` binds each input to literal / earlier-step output / `handoff_card` card / available field (`cards_json`, `available_json`, `forward_refs`); `plan_dryrun` expands the same tokens from `samples_json`/`produces_json` and type-checks against `schema_json` (`trace`, `first_failure`). "Bound to what" and "resolves to which typed value" are one rehearsal | `apps/plan_readiness/manifest.py`, `apps/plan_dryrun/manifest.py` |
| plan_validate, step_orderer, parallel_planner, plan_readiness, plan_dryrun | Five apps emit the same next step: `workflow_params` sketches ready to paste into `workflow` (`plan_validate` `workflow_params`; `step_orderer` `next_hint`; `parallel_planner` `workflow_params` + `digest_params`; `plan_dryrun` `workflow_params`; `plan_readiness` `validate_hint`/`workflow_hint`). Five tabs handing one launch | all five `apps/<id>/manifest.py` outputs |
| plan_policy_gate, effect_audit (run_control) | `plan_policy_gate.eval` optionally consumes an `effect_audit` report to judge `require_confirm_for_irreversible` — the policy gate re-derives side-effect classes its neighbor already emits. Fold the classification input, not the classifier (the classifier lives in run_control `safety` mode; see `proposals/merge/run_control.md`) | `apps/plan_policy_gate/manifest.py` (policy params `deny_apps`, `require_confirm_apps`, `max_external_effects`, `require_confirm_for_irreversible`) |
| goal_gate, change_scorecard | Same aggregation engine over different rows: normalize many signals to per-row verdicts, emit counts + a boolean gate flag + a `score` + a failing-ids list + a next-action hint (`goal_gate`: `met/unmet/unknown`, `done`, `score`, `unmet`, `next_hint`; `change_scorecard`: `pass/fail/unknown` rows, `ready`, `score`, `blocking`, `git_hint`). Criteria scoring and gate-flag scoring are one scoreboard with two row sources | `apps/goal_gate/manifest.py`, `apps/change_scorecard/manifest.py` |
| plan_validate, plan_readiness, plan_dryrun, plan_policy_gate, step_orderer, parallel_planner, goal_gate, change_scorecard | Every app emits its own boolean gate verdict under a different name (`valid`, `ready`, `dry_ok`, `permitted`, `ready`, `done`, `ready`) on incomparable scales. No single "should I launch this?" decision exists, so the agent opens 5–7 tabs and re-combines verdicts by eye each turn — and a single red verdict is lost in the noise | all eight `apps/<id>/manifest.py` outputs |
| launch_gate (queued, `proposals/launch_gate/SPEC.md`) | Accepted 2026-11-19, queued in `queues/media.md`, NOT built. Deterministic offline pre-launch verdict joiner: normalize readiness/dryrun/policy/effect/provenance/budget reports to `pass\|warn\|block\|missing\|unknown` and emit one `go\|conditional\|no-go` decision with `blocking`/`warnings`/`missing` rows. This is the missing join for ALL of the above — folded as a mode, NOT a 9th app | `proposals/launch_gate/SPEC.md` |

## 2. Survivor design — one app: `plan_validate` (enriched)

Keep the existing `apps/plan_validate/` dir (earliest built 2026-11-17,
existing entry point `recipe_book.export → plan_validate → workflow`,
stateless read-only). The `mode` param selects the lens; every mode keeps its
current input/output contract (params/outputs below are the union of the
existing manifests, namespaced per mode where they clash). Extension-only:
imports `core.app.app_manager.AppHandler` + `apps/_lib.*` only; stdlib
`json/re/heapq/collections`; no execution, no writes, no network.
`goal_gate` state (`set`/`capture` named goals + snapshots) is the only
tab-state; all other modes stay stateless like today.

### 2.1 Enriched manifest sketch

```python
MANIFEST = {
    "app_id": "plan_validate",
    "name": "Plan Validate",
    "description": (
        "Unified pre-flight gate for composed runs: one mode param selects "
        "shape/order/waves/readiness/dryrun/policy/outcome/score/join lenses "
        "over a workflow step list; every lens emits capped rows, a boolean "
        "gate flag and ready-to-paste workflow / task_board / goal_gate / "
        "notify handoffs, and the join lens folds them into a single "
        "go|conditional|no-go launch decision. Stdlib, tab-state, no I/O."
    ),
    "parameters": [
        {"name": "mode", "type": "string", "required": True, "enum": [
            "shape", "order", "waves", "readiness", "dryrun", "policy",
            "outcome", "score", "join"]},
        # shared transport (all modes)
        {"name": "op", "type": "string", "default": "run"},
        {"name": "steps", "type": "list", "default": []},
        {"name": "steps_json", "type": "string", "default": "[]"},
        {"name": "max_steps", "type": "integer", "default": 16},
        {"name": "max_rows", "type": "integer", "default": 20},
        {"name": "max_chars", "type": "integer", "default": 300},
        {"name": "timeout_seconds", "type": "integer", "default": 5},
        {"name": "agent_id", "type": "string", "default": ""},
        {"name": "state_json", "type": "string", "default": ""},
        # shape (current plan_validate)
        {"name": "known_apps", "type": "list"},
        {"name": "param_schema", "type": "object"},
        {"name": "strict", "type": "boolean", "default": True},
        # order (step_orderer)
        {"name": "produces", "type": "object"},
        {"name": "seed_fields", "type": "list"},
        {"name": "stable", "type": "boolean", "default": True},
        # waves (parallel_planner)
        {"name": "max_waves", "type": "integer", "default": 30},
        # readiness (plan_readiness)
        {"name": "cards_json", "type": "string", "default": "[]"},
        {"name": "available_json", "type": "string", "default": "[]"},
        {"name": "require_produces", "type": "boolean", "default": True},
        # dryrun (plan_dryrun)
        {"name": "samples_json", "type": "string", "default": "{}"},
        {"name": "schema_json", "type": "string", "default": "{}"},
        # policy (plan_policy_gate)
        {"name": "policies_state", "type": "string", "default": ""},
        {"name": "deny_apps", "type": "list"},
        {"name": "require_confirm_apps", "type": "list"},
        {"name": "max_external_effects", "type": "integer"},
        {"name": "require_confirm_for_irreversible", "type": "boolean", "default": True},
        # outcome (goal_gate)
        {"name": "goal", "type": "object"},
        {"name": "observations", "type": "object"},
        {"name": "on_unmet", "type": "string", "default": "replan",
         "enum": ["replan", "resume", "refine_question", "report"]},
        # score (change_scorecard)
        {"name": "results", "type": "object"},
        {"name": "gates", "type": "list"},
        {"name": "required", "type": "list"},
        # join (launch_gate)
        {"name": "reports_json", "type": "string", "default": "{}"},
        {"name": "allow_conditional", "type": "boolean", "default": True},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "required": True},
        {"name": "mode", "type": "string"},
        {"name": "valid", "type": "boolean"},
        {"name": "ready", "type": "boolean"},
        {"name": "dry_ok", "type": "boolean"},
        {"name": "permitted", "type": "boolean"},
        {"name": "done", "type": "boolean"},
        {"name": "verdict", "type": "string"},
        {"name": "score", "type": "string"},
        {"name": "counts", "type": "object"},
        {"name": "issues", "type": "list"},
        {"name": "blocking", "type": "list"},
        {"name": "warnings", "type": "list"},
        {"name": "missing", "type": "list"},
        {"name": "ordered_steps", "type": "string"},
        {"name": "waves", "type": "list"},
        {"name": "report", "type": "string"},
        {"name": "workflow_hint", "type": "string"},
        {"name": "task_hint", "type": "string"},
        {"name": "goal_hint", "type": "string"},
        {"name": "notify_hint", "type": "string"},
        {"name": "truncated", "type": "boolean"},
        {"name": "error", "type": "string"},
    ],
}
```

### 2.2 Join semantics (binding, from `proposals/launch_gate/SPEC.md`)

`join` mode normalizes each supplied report (any subset of
`shape`/`order`/`waves`/`readiness`/`dryrun`/`policy`/`outcome`/`score`
snapshots, plus `run_control` `safety`/`budget`/`lineage` shapes) to a fixed
`pass|warn|block|missing|unknown` verdict, then emits one
`go|conditional|no-go` decision with `blocking`/`warnings`/`missing` rows
each naming the owning step/app. `strict=true` (default): a missing required
report blocks. Absence is never a pass. `workflow_hint` is populated ONLY on
`go`.

### 2.3 Per-mode user-visible capability (why not just a handoff sketch)

| Mode (folds) | Thing the agent could NOT do before |
|---|---|
| `shape` (plan_validate) | Get a well-formedness verdict on a step list (known app_ids, param shapes, duplicate/unbound refs) with a paste-ready `workflow_params` sketch — malformed plans die before fan-out instead of failing at step 4 |
| `order` (step_orderer) | Get steps back in dependency order with `moves` reasons plus `unresolved`/`cycles` — the correct permutation is computed once instead of re-derived by hand |
| `waves` (parallel_planner) | Get Kahn dependency levels with write-write conflicts flagged and parallel-safe fan-out waves — independent work runs together without races, conflicting writes serialize |
| `readiness` (plan_readiness) | Get every required input bound to a concrete source (literal / earlier output / named card / available field) with forward refs flagged — unbound inputs are named before launch |
| `dryrun` (plan_dryrun) | Get a whole-plan data-flow rehearsal (tokens expanded from samples, types checked) with `first_failure` — the break point is named before anything executes |
| `policy` (plan_policy_gate) | Get a per-step `allowed\|confirm_required\|denied\|unknown` permit verdict with reasons — irreversible/external steps need an explicit permit instead of an improvised judgement |
| `outcome` (goal_gate) | Set acceptance criteria, capture observation snapshots, and get a `done` scoreboard with `unmet` ids and a next action — "did the run meet its goal" is scored, not guessed |
| `score` (change_scorecard) | Get finished dev-gate flags normalized to `pass/fail/unknown` with a `blocking` list in fix priority — the commit/no-commit call is one flag, not 8 tabs |
| `join` (launch_gate) | Get the single `go\|conditional\|no-go` launch decision joining all of the above with blocking rows naming the owning step — one gate answers "should I launch this?" |

## 3. Deletion / fold list

Delete these 7 app dirs on implementation (handler + manifest each):
`apps/step_orderer/`, `apps/parallel_planner/`, `apps/plan_readiness/`,
`apps/plan_dryrun/`, `apps/plan_policy_gate/`, `apps/goal_gate/`,
`apps/change_scorecard/`.
Single survivor: `apps/plan_validate/` (enriched manifest + handler per §2;
`mode` required, defaults preserve current `shape` behavior for old callers).

KEEP as-is (out of scope, do not merge): `apps/workflow/` (the only
executor; survivor emits sketches to it, never executes),
`apps/handoff_card/` (stateful variable store + flat `bind`; see
`proposals/merge/run_control.md`), `apps/recipe_book/` (recipe storage),
`apps/value_provenance/` (value-lineage lens; feeds `join` as a report
shape — folded into run_control, NOT here).

## 4. Migration notes

- Mark `proposals/launch_gate/SPEC.md` **superseded-by-merge**: fold its
  manifest sketch (`eval|list|clear`, `reports_json`, `strict`,
  `allow_conditional`, verdict normalization, `go|conditional|no-go`
  decision, handoff hints) into `plan_validate` `join` mode. NEVER build
  `launch_gate` as a separate app.
- Remove the `launch_gate` entry from `queues/media.md` (ideate/gate action
  at implementation time); the decision it promised is delivered by
  `plan_validate` `join` mode.
- `plan_policy_gate.eval`'s optional `effect_audit` report input becomes the
  `run_control` `safety`-mode shape (fixed effect classes
  `read_only|guarded_write|external_effect|irreversible` + point of no
  return); `join` mode accepts the same shape. No classifier is reimplemented
  here.
- `goal_gate` consumers (`run_report`, `criterion_trace`, `join` mode)
  re-point at `plan_validate` `outcome`-mode snapshots (`goal_state` /
  `observations_state`); the condition vocabulary
  (`eq|ne|contains|gt|lt|exists|non_empty|count_at_least`) is unchanged.
- `change_scorecard`'s extraction table (gate-name → pass/fail) moves
  verbatim into `score` mode; its `commit_message` / `git` / `read_from_file`
  hints become `score`-mode outputs.
- No `_lib` changes in this SPEC; if the implementer finds duplicated
  token-extract / graph-build code across modes, file
  `proposals/_lib-requests.md` (gate owns `_lib`).

## 5. Simulator checks (run at implementation time, agent.md binding)

Observe, don't assert — one smoke per bullet via `tests/sim_observe.py`
semantics (open → execute → READ full context):
1. Manifest parses (`check_manifest` clean); interface renders ≤50 lines.
2. One smoke per mode (9): `shape` on a step list with an unknown app_id +
   an unbound ref; `order` on mis-ordered steps (moves named);
   `waves` on independent steps (2+ labels in one wave) + a write-write
   conflict (serialized); `readiness` on an unbound input (blocking step
   named); `dryrun` on a type mismatch (`first_failure` named); `policy`
   on a denied app (permit=false); `outcome` on set→capture→eval with one
   unmet criterion (`done=false`, `unmet` id); `score` on mixed gate flags
   (`blocking` names the red gate); `join` on mixed reports (single
   `go|conditional|no-go` with owning step/app per row).
3. Handoff paste proof: paste `join`-mode `workflow_hint` (on `go`) into
   `workflow`; must fan out. Paste `outcome`-mode `next_hint` on unmet
   into the named app; must `success=True`.
4. Join proof: same plan through all 8 lens modes, then `join` — one red
   lens yields no-go with exactly that lens's rows in `blocking`; absent
   required report with `strict=true` yields no-go (`missing` names it),
   never a silent pass.
5. Caps proof: oversized step list sets `truncated=true`; empty steps is a
   clean error, never an empty pass.
6. Drift proof: simulator `_dispatch` accepts exactly what production
   `AgentRunner` accepts for the enriched manifest (agent.md §3 binding).
