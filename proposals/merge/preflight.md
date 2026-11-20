# MERGE SPEC — `preflight` cluster, SPLIT A (`plan_validate` survivor)

Status: IMPLEMENTED — survivor `apps/plan_validate/` built (3 modes
shape/order/waves over one shared step-parse + token-extract/graph-build core;
folded `apps/step_orderer/` + `apps/parallel_planner/` deleted). Bloat gate PASS
(modes 3<=8, params 13<=14, handler 809<=900 LOC, interface <=10 lines/mode,
stdlib+requirements only, deleted 2>=2, net 2 deleted - 0 created = -2>=1
decrease); simulator smoke per mode observed in `tests/sim_observe.py` (shape
unbound_ref/unknown_app named, order move named, waves 2-label fan-out +
write-write serialization, shape workflow_params -> workflow, waves flatten ==
order, caps truncated, empty steps clean error). Merge-check #9657 PASS
(2026-11-20): BLOAT/SMOKE/PATHS all PASS; README app table + BATCH-QUEUE
regenerated for the survivor.
SPLIT A of the original 9-mode `preflight` cluster SPEC (split 2026-11-20:
the original sketch exceeded bloat budgets — 9 modes > 8, 35 params > 14,
handler > 900 LOC estimated). This slice owns the **step-list front end**:
parse one `{app_id, tab_label?, params?}` list, extract the same
`{{label.field}}` consumption tokens, build ONE producer→consumer graph, and
render the three structural lenses (well-formedness, dependency order,
parallel waves) from that single graph. The pre-launch binding half is SPLIT
B: `proposals/merge/plan_rehearsal.md` (survivor `apps/plan_rehearsal/`,
modes `readiness|dryrun|policy`). The decision half is SPLIT C:
`proposals/merge/launch_decision.md` (survivor `apps/launch_decision/`, modes
`outcome|score|join`). Do NOT implement this file together with SPLIT B or
SPLIT C — each split is an independent SPEC with its own survivor, deletion
list and commit.
Scope: 2 live apps folded as modes of ONE survivor `apps/plan_validate/`
(existing; `mode` defaults preserve current `shape` behavior for old callers).

## 1. Overlap table

All refs are `apps/<id>/manifest.py` + `apps/<id>/handler.py` (header
docstrings confirm the behavior; original overlap rows from the superseded
9-mode SPEC, rows 1/2/3/4 + the shared next-step handoff).

| Apps (overlap group) | Duplicated behavior | File refs |
|---|---|---|
| plan_validate, step_orderer, parallel_planner | Same front end three times: parse one `{app_id, tab_label?, params?}` step list, extract the same `{{label.field}}` consumption tokens, build the same producer→consumer edge set. `plan_validate` flags unbound refs (`_REF_RE`), `step_orderer` topologically sorts them (heapq topo), `parallel_planner` assigns Kahn levels over them. One graph parsed by three apps | `apps/plan_validate/manifest.py` (`steps`, `strict`), `apps/step_orderer/manifest.py` (`steps`, `produces`, `seed_fields`), `apps/parallel_planner/manifest.py` (`steps`, `produces`) |
| step_orderer, parallel_planner | Both emit order-fix verdicts over the identical edge set: `ordered_steps` + `moves`/`unresolved`/`cycles` + `ready` vs `waves` + `serialized`/`unresolved`/`cycles` + `ready`. A total order and a level assignment are two views of one sort, not two capabilities | `apps/step_orderer/manifest.py`, `apps/parallel_planner/manifest.py` |
| plan_validate, step_orderer, parallel_planner | Three apps emit the same next step: `workflow_params` sketches ready to paste into `workflow` (`plan_validate` `workflow_params`; `step_orderer` `next_hint`; `parallel_planner` `workflow_params` + `digest_params`). Three tabs handing one launch | all three `apps/<id>/manifest.py` outputs |

## 2. Survivor design — one app: `plan_validate` (SPLIT A)

Keep the existing `apps/plan_validate/` dir (earliest built 2026-11-17,
entry point `recipe_book.export → plan_validate → workflow`, stateless
read-only). The `mode` param selects the lens; every mode keeps its current
input/output contract (params/outputs below are the union of the three
existing manifests, namespaced per mode where they clash). Extension-only:
imports `core.app.app_manager.AppHandler` + `apps/_lib.*` only; stdlib
`json/re/heapq/collections`; no execution, no writes, no network.

### 2.1 Enriched manifest sketch

```python
MANIFEST = {
    "app_id": "plan_validate",
    "name": "Plan Validate",
    "description": (
        "Unified step-list front end for composed runs: one mode param selects "
        "shape/order/waves lenses over a workflow step list; all three share one "
        "producer-consumer graph built from {{label.field}} tokens. shape emits "
        "a well-formedness verdict, order a dependency order with moves, waves "
        "parallel-safe Kahn levels with conflicts flagged. Stdlib, read-only, "
        "ready-to-paste workflow sketches; no execution or I/O."
    ),
    "parameters": [
        {"name": "mode", "type": "string", "required": True, "enum": [
            "shape", "order", "waves"]},
        {"name": "steps", "type": "string", "default": ""},
        {"name": "max_steps", "type": "integer", "default": 12},
        {"name": "max_rows", "type": "integer", "default": 12},
        {"name": "max_chars", "type": "integer", "default": 4000},
        {"name": "known_apps", "type": "list", "default": []},
        {"name": "param_schema", "type": "object", "default": {}},
        {"name": "strict", "type": "boolean", "default": True},
        {"name": "produces", "type": "object", "default": {}},
        {"name": "seed_fields", "type": "list", "default": []},
        {"name": "stable", "type": "boolean", "default": True},
        {"name": "max_waves", "type": "integer", "default": 30},
        {"name": "agent_id", "type": "string", "default": ""},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "required": True},
        {"name": "mode", "type": "string"},
        {"name": "valid", "type": "boolean"},
        {"name": "ordered_steps", "type": "string"},
        {"name": "waves", "type": "list"},
        {"name": "moves", "type": "list"},
        {"name": "unresolved", "type": "list"},
        {"name": "cycles", "type": "list"},
        {"name": "ready", "type": "boolean"},
        {"name": "issues", "type": "list"},
        {"name": "report", "type": "string"},
        {"name": "workflow_params", "type": "string"},
        {"name": "truncated", "type": "boolean"},
        {"name": "error", "type": "string"},
    ],
}
```

Budget accounting (binding, mirrors `scripts/bloat_check.py`):
modes = `len(mode.enum)` = **3 ≤ 8**; params = **13 ≤ 14**; handler target
**< 900 LOC** (one shared step parser + one shared token-extract/graph-build
core; no per-mode re-implemented walkers); interface ≤ **50 lines per mode**
via `apps/_lib/interface` (one compact line per output); no third-party imports
(stdlib + `requirements.txt` only); deletions **2 ≥ 2**, catalog net
**2 deleted − 0 created = 2 ≥ 1** (survivor is existing `plan_validate`).

`shape` keeps the current `plan_validate` contract verbatim (unknown_app /
bad_param / duplicate / unbound issues + `workflow_params`); `order` and
`waves` are new lenses over the same graph, not new front ends.

### 2.2 Per-mode user-visible capability (why not just a handoff sketch)

| Mode (folds) | Thing the agent could NOT do before |
|---|---|
| `shape` (plan_validate) | Get a well-formedness verdict on a step list (known app_ids, param shapes, duplicate/unbound refs) with a paste-ready `workflow_params` sketch — malformed plans die before fan-out instead of failing at step 4 |
| `order` (step_orderer) | Get steps back in dependency order with `moves` reasons plus `unresolved`/`cycles` — the correct permutation is computed once instead of re-derived by hand |
| `waves` (parallel_planner) | Get Kahn dependency levels with write-write conflicts flagged and parallel-safe fan-out waves — independent work runs together without races, conflicting writes serialize |

## 3. Deletion list

Delete these 2 app dirs on implementation (handler + manifest each):
`apps/step_orderer/`, `apps/parallel_planner/`.
Single survivor: `apps/plan_validate/` (enriched manifest + handler per §2).

KEEP as-is (out of scope, do not merge): all apps owned by SPLIT B
(`plan_readiness`/`plan_dryrun`/`plan_policy_gate`) and SPLIT C
(`goal_gate`/`change_scorecard`), plus `workflow/` (the only executor),
`handoff_card/`, `recipe_book/`, `value_provenance/`.

## 4. Migration notes

- SPLIT of the superseded 9-mode `preflight` SPEC. The pre-launch binding
  half folded under SPLIT B `proposals/merge/plan_rehearsal.md` —
  `readiness/dryrun/policy`; the decision half under SPLIT C
  `proposals/merge/launch_decision.md` — `outcome/score/join`; do not re-add
  those as modes here.
- Existing handoffs that name deleted app_ids (`step_orderer` `next_hint`,
  `parallel_planner` `digest_params`) must be re-pointed at `plan_validate`
  mode params at implementation time.
- No queued proposals belong to this split. `launch_gate` (`proposals/
  launch_gate/SPEC.md`) belongs to SPLIT C `join` mode — never build it as a
  separate app.
- No `_lib` changes in this SPEC; if the implementer finds duplicated
  token-extract / graph-build code across modes, file
  `proposals/_lib-requests.md` (gate owns `_lib`).

## 5. Simulator checks (run at implementation time, agent.md binding)

Observe, don't assert — one smoke per bullet via `tests/sim_observe.py`
semantics (open → execute → READ full context):
1. Manifest parses (`check_manifest` clean); interface renders ≤50 lines.
2. One smoke per mode (3): `shape` on a step list with an unknown app_id + an
   unbound ref (issues named); `order` on mis-ordered steps (`moves` named);
   `waves` on independent steps (2+ labels in one wave) + a write-write
   conflict (serialized).
3. Chain proof: `shape` `workflow_params` pasted into `workflow` fans out
   with `success=True`; `order` `workflow_params` keeps the same step set as
   `shape`; `waves` flattened equals `order` `ordered_steps`.
4. Caps proof: oversized step list sets `truncated=true`; empty steps is a
   clean error, never an empty pass.
5. Drift proof: simulator `_dispatch` accepts exactly what production
   `AgentRunner` accepts for the enriched manifest (agent.md §3 binding).
