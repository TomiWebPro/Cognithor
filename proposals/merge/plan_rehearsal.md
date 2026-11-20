# MERGE SPEC — `preflight` cluster, SPLIT B (`plan_rehearsal` survivor)

Status: IMPLEMENTED — survivor `apps/plan_rehearsal/` built (3 modes
readiness/dryrun/policy over one shared step-normalization/token-expansion
walk + one permit fold); folded `plan_readiness` / `plan_dryrun` /
`plan_policy_gate` deleted. Bloat gate PASS (modes 3<=8, params 12<=14,
handler 732<=900 LOC, stdlib-only, deleted 3>=2, net +2); simulator smoke
per mode observed in `tests/sim_observe.py`.
SPLIT B of the original 9-mode `preflight` cluster SPEC (split 2026-11-20:
the original sketch exceeded bloat budgets — 9 modes > 8, 35 params > 14,
handler > 900 LOC estimated). This slice owns the **pre-launch binding /
rehearsal primitive**: resolve every required step input before launch, check
whether it binds to a literal / earlier-step output / named card / available
field, expand its tokens against samples and type-check them, and judge the
per-step side-effect permit. The step-list front end is SPLIT A:
`proposals/merge/preflight.md` (survivor `apps/plan_validate/`, modes
`shape|order|waves`). The decision half is SPLIT C:
`proposals/merge/launch_decision.md` (survivor `apps/launch_decision/`, modes
`outcome|score|join`). Do NOT implement this file together with SPLIT A or
SPLIT C — each split is an independent SPEC with its own survivor, deletion
list and commit.
Scope: 3 live apps folded as modes of ONE survivor `apps/plan_rehearsal/`.

## 1. Overlap table

All refs are `apps/<id>/manifest.py` + `apps/<id>/handler.py` (header
docstrings confirm the behavior; original overlap rows from the superseded
9-mode SPEC, rows 4/5/6).

| Apps (overlap group) | Duplicated behavior | File refs |
|---|---|---|
| plan_readiness, plan_dryrun | Same walk twice: resolve every required step input before launch. `plan_readiness` binds each input to literal / earlier-step output / `handoff_card` card / available field (`cards_json`, `available_json`, `forward_refs`); `plan_dryrun` expands the same tokens from `samples_json`/`produces_json` and type-checks against `schema_json` (`trace`, `first_failure`). "Bound to what" and "resolves to which typed value" are one rehearsal | `apps/plan_readiness/manifest.py`, `apps/plan_dryrun/manifest.py` |
| plan_validate, plan_readiness, plan_dryrun, plan_policy_gate, step_orderer, parallel_planner | Six apps emit the same next step: `workflow_params` sketches ready to paste into `workflow` (`plan_validate` `workflow_params`; `step_orderer` `next_hint`; `parallel_planner` `workflow_params` + `digest_params`; `plan_dryrun` `workflow_params`; `plan_readiness` `validate_hint`/`workflow_hint`; `plan_policy_gate` permit hint). Six tabs handing one launch | all six `apps/<id>/manifest.py` outputs |
| plan_policy_gate, effect_audit (run_control) | `plan_policy_gate.eval` optionally consumes an `effect_audit` report to judge `require_confirm_for_irreversible` — the policy gate re-derives side-effect classes its neighbor already emits. Fold the classification input, not the classifier (the classifier lives in run_control `safety` mode; see `proposals/merge/run_control.md`) | `apps/plan_policy_gate/manifest.py` (policy params `deny_apps`, `require_confirm_apps`, `max_external_effects`, `require_confirm_for_irreversible`) |

## 2. Survivor design — one app: `plan_rehearsal` (SPLIT B)

One offline, read-only app (never executes steps, no writes, no network).
The `mode` param selects the lens; every mode keeps its current input/output
contract (params/outputs below are the union of the three existing manifests,
namespaced per mode where they clash, consolidated to ≤14 params).
Extension-only: imports `core.app.app_manager.AppHandler` + `apps/_lib.*`
only; stdlib `json/re`; no execution, no writes, no network. All modes are
stateless rehearsals over explicit JSON; `policies_state` seeds an optional
policy snapshot read verbatim.

### 2.1 Enriched manifest sketch

```python
MANIFEST = {
    "app_id": "plan_rehearsal",
    "name": "Plan Rehearsal",
    "description": (
        "Pre-launch binding and rehearsal for composed runs: one mode param "
        "selects readiness/dryrun/policy over a workflow step list. readiness "
        "binds each required input and flags forward refs; dryrun expands tokens "
        "against samples and type-checks them; policy emits a per-step permit "
        "verdict from a fixed side-effect class input. One shared binding walk; "
        "stdlib, read-only, no execution or I/O."
    ),
    "parameters": [
        {"name": "mode", "type": "string", "required": True, "enum": [
            "readiness", "dryrun", "policy"]},
        {"name": "steps", "type": "string", "default": ""},
        {"name": "max_steps", "type": "integer", "default": 12},
        {"name": "max_rows", "type": "integer", "default": 20},
        {"name": "max_chars", "type": "integer", "default": 4000},
        # readiness + dryrun (one binding/expansion shape)
        {"name": "cards_json", "type": "string", "default": "[]"},
        {"name": "available_json", "type": "string", "default": "[]"},
        {"name": "require_produces", "type": "boolean", "default": True},
        {"name": "samples_json", "type": "string", "default": "{}"},
        {"name": "schema_json", "type": "string", "default": "{}"},
        # policy (permit verdict over fixed side-effect classes)
        {"name": "policies_state", "type": "string", "default": ""},
        {"name": "opts_json", "type": "string", "default": "{}"},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "required": True},
        {"name": "mode", "type": "string"},
        {"name": "ready", "type": "boolean"},
        {"name": "dry_ok", "type": "boolean"},
        {"name": "permitted", "type": "boolean"},
        {"name": "forward_refs", "type": "list"},
        {"name": "trace", "type": "list"},
        {"name": "first_failure", "type": "string"},
        {"name": "permits", "type": "list"},
        {"name": "report", "type": "string"},
        {"name": "workflow_params", "type": "string"},
        {"name": "hints", "type": "object"},
        {"name": "truncated", "type": "boolean"},
        {"name": "error", "type": "string"},
    ],
}
```

Budget accounting (binding, mirrors `scripts/bloat_check.py`):
modes = `len(mode.enum)` = **3 ≤ 8**; params = **12 ≤ 14**; handler target
**< 900 LOC** (one shared binding/token-expansion walk + one permit fold over
an externally supplied effect-class input; no per-mode re-implemented
walkers); interface ≤ **50 lines per mode** via `apps/_lib/interface` (one
compact line per output); no third-party imports (stdlib + `requirements.txt`
only); deletions **3 ≥ 2**, catalog net **3 deleted − 1 created = 2 ≥ 1**.

`opts_json` consolidates the original per-mode knobs unchanged:
`deny_apps`, `require_confirm_apps`, `max_external_effects`,
`require_confirm_for_irreversible`, plus readiness/dryrun hints. The
side-effect classification itself is NOT reimplemented here: `policy` reads
the fixed classes (`read_only|guarded_write|external_effect|irreversible` +
point of no return) from `run_control` `safety` mode (see
`proposals/merge/run_control.md`) via `policies_state`.

### 2.2 Per-mode user-visible capability (why not just a handoff sketch)

| Mode (folds) | Thing the agent could NOT do before |
|---|---|
| `readiness` (plan_readiness) | Get every required input bound to a concrete source (literal / earlier output / named card / available field) with forward refs flagged — unbound inputs are named before launch |
| `dryrun` (plan_dryrun) | Get a whole-plan data-flow rehearsal (tokens expanded from samples, types checked) with `first_failure` — the break point is named before anything executes |
| `policy` (plan_policy_gate) | Get a per-step `allowed|confirm_required|denied|unknown` permit verdict with reasons — irreversible/external steps need an explicit permit instead of an improvised judgement |

## 3. Deletion list

Delete these 3 app dirs on implementation (handler + manifest each):
`apps/plan_readiness/`, `apps/plan_dryrun/`,
`apps/plan_policy_gate/`.
Single survivor: `apps/plan_rehearsal/` (`manifest.py` + `handler.py` per §2).

KEEP as-is (out of scope, do not merge): all apps owned by SPLIT A
(`plan_validate` survivor, `step_orderer`, `parallel_planner`) and SPLIT C
(`goal_gate`, `change_scorecard`), plus `workflow/`, `handoff_card/`,
`recipe_book/`, `value_provenance/`.

## 4. Migration notes

- SPLIT of the superseded 9-mode `preflight` SPEC. The step-list front end
  folded under SPLIT A `proposals/merge/preflight.md` — `shape/order/waves`;
  the decision half under SPLIT C `proposals/merge/launch_decision.md` —
  `outcome/score/join`; do not re-add those as modes here.
- Cross-survivor handoffs (re-point at implementation time): `readiness` /
  `dryrun` / `policy` `workflow_params` + hints → SPLIT A `plan_validate`
  params and `workflow`; `policy` permit rows → SPLIT C `join` mode as a
  report shape. No classifier is duplicated across survivors.
- Existing handoffs that name deleted app_ids (`plan_readiness`
  `validate_hint`/`workflow_hint`, `plan_dryrun` `workflow_params`,
  `plan_policy_gate` permit hint) must be re-pointed at `plan_rehearsal`
  mode params at implementation time.
- No queued proposals belong to this split. `launch_gate` belongs to SPLIT C
  `join` mode — never build it as a separate app.
- No `_lib` changes in this SPEC; if the implementer finds duplicated
  binding / token-expansion code across modes, file
  `proposals/_lib-requests.md` (gate owns `_lib`).

## 5. Simulator checks (run at implementation time, agent.md binding)

Observe, don't assert — one smoke per bullet via `tests/sim_observe.py`
semantics (open → execute → READ full context):
1. Manifest parses (`check_manifest` clean); interface renders ≤50 lines.
2. One smoke per mode (3): `readiness` on an unbound input (blocking step
   named); `dryrun` on a type mismatch (`first_failure` named); `policy` on a
   denied app (`permitted=false`, reason named).
3. Chain proof: `readiness` `workflow_params` and `dryrun` `workflow_params`
   both paste into `workflow` with `success=True`; a `readiness` bound input
   feeds `dryrun` `samples_json` without re-pasting.
4. Separation proof: an unbound input in `readiness` is never a pass in
   `dryrun`; a denied app in `policy` yields `permitted=false` without
   executing; empty input is a clean error, never an empty pass.
5. Caps proof: oversized step list sets `truncated=true`.
6. Drift proof: simulator `_dispatch` accepts exactly what production
   `AgentRunner` accepts for the enriched manifest (agent.md §3 binding).
