# MERGE SPEC — `run_control` cluster, SPLIT B (`run_diagnose` survivor)

Status: IMPLEMENTED — survivor `apps/run_diagnose/` built (8 modes check/drift/
diagnose/replan/report/bridge/shape/lineage over one plan/step comparison
engine + one value lens); folded `step_check` / `plan_drift` / `criterion_trace`
/ `replan` / `run_report` / `param_bridge` / `contract_ledger` /
`contract_diff` / `value_provenance` deleted. Bloat gate PASS (modes 8<=8,
params 14<=14, handler <900 LOC, stdlib-only, deleted 9>=2, net 9 deleted -
1 created = 8>=1); simulator smoke per mode observed in `tests/sim_observe.py`,
interface <=50 lines per mode.
SPLIT B of the original 23-mode `run_control` cluster SPEC (split 2026-11-20:
the original sketch exceeded bloat budgets — 23 modes > 8, 50 params > 14,
handler > 900 LOC estimated). The diagnose / shape-lineage half of the original
cluster is this file. The run-memory + governance half is SPLIT A:
`proposals/merge/run_control.md` (survivor `apps/run_control/`, modes
`trace|budget|checkpoint|memo|recover|safety|undo`). The control-flow + planning
half is SPLIT C: `proposals/merge/run_compose.md` (survivor `apps/run_compose/`,
modes `route|merge|repeat|capture|match|select|decompose|plan`). Do NOT
implement this file together with SPLIT A or SPLIT C — each split is an
independent SPEC with its own survivor, deletion list and commit.
Scope: 9 live apps folded as modes of ONE survivor `apps/run_diagnose/`
(`contract_ledger` + `contract_diff` deliberately fold into one `shape` mode).

## 1. Overlap table

All refs are `apps/<id>/manifest.py` + `apps/<id>/handler.py` (header
docstrings confirm the behavior; rows from the superseded 23-mode SPEC that
belong to this half).

| Apps (overlap group) | Duplicated behavior | File refs |
|---|---|---|
| plan_drift, criterion_trace, replan, run_report | A linear diagnose pipeline currently four apps: plan-vs-actual adherence (`matched/out_of_order/skipped/added` + `adherence`), criterion→failing-step ownership (`satisfied/partial/unsatisfied/unknown` + `redo_queue`), fresh remaining-steps plan (`remaining_steps` + replacements + gaps), retrospective verdict (`delivered/partial/failed/unknown` + gaps + cost). Drift → ownership → new plan → verdict is one workflow | `apps/plan_drift/manifest.py`, `apps/criterion_trace/manifest.py`, `apps/replan/manifest.py`, `apps/run_report/manifest.py` |
| step_check, contract_ledger, contract_diff, param_bridge, value_provenance | Five lenses on one observed-vs-expected value/shape pipeline: judge a live result against required/forbidden keys + types (`passed`), record observed `{accepts, produces}` shapes (`observe/suggest`), diff baseline vs observed (`breaking` + score), coerce an output object into next params with validity (`bridge`), and trace field lineage/taint (`trustworthy`). Check → record → diff → bridge → trace is one data story | `apps/step_check/manifest.py`, `apps/contract_ledger/manifest.py`, `apps/contract_diff/manifest.py`, `apps/param_bridge/manifest.py`, `apps/value_provenance/manifest.py` |
| all 8 modes | Every app emits its own verdict under a different name (`passed`, `drifted`, `delivered/partial/failed`, `breaking`, `valid`, `trustworthy`, `ready`). No two flags are comparable, so the agent re-derives "is this run healthy and are its values trustworthy" from a pile of tabs every turn | all 9 `apps/<id>/manifest.py` outputs |

## 2. Survivor design — one app: `run_diagnose` (SPLIT B)

One tab-state, offline, read-only app (never executes code or writes outside
its own tab). The `mode` param selects the lens; every mode keeps its current
input/output contract (params/outputs below are the union of the existing
manifests, namespaced per mode where they clash, consolidated to ≤14 params).
Extension-only: imports `core.app.app_manager.AppHandler` + `apps/_lib.*`
only; stdlib `json/re/collections`; no execution, no writes, no network. Every
mode is a stateless diagnostic lens over explicit JSON; `state_json` seeds/
transplants report/shape snapshots for the offline path.

### 2.1 Enriched manifest sketch

```python
MANIFEST = {
    "app_id": "run_diagnose",
    "name": "Run Diagnose",
    "description": (
        "Mid/post-run diagnostic pipeline: one mode param selects check/drift/"
        "diagnose/replan/report/bridge/shape/lineage lenses. Adherence, "
        "criterion ownership, fresh plans and verdicts share one pipeline; "
        "observed-vs-expected shapes, coercion and lineage share one value "
        "lens. Stdlib, tab-state, no I/O."
    ),
    "parameters": [
        {"name": "mode", "type": "string", "required": True, "enum": [
            "check", "drift", "diagnose", "replan", "report", "bridge",
            "shape", "lineage"]},
        {"name": "op", "type": "string", "default": "run"},
        {"name": "state_json", "type": "string", "default": ""},
        {"name": "max_rows", "type": "integer", "default": 20},
        {"name": "max_chars", "type": "integer", "default": 300},
        # diagnose pipeline: plan / actual / goal / trace shapes
        {"name": "plan_json", "type": "string", "default": "[]"},
        {"name": "actual_json", "type": "string", "default": "[]"},
        {"name": "goal_json", "type": "string", "default": "{}"},
        {"name": "trace_json", "type": "string", "default": "{}"},
        # check / value-shape lenses
        {"name": "expect_json", "type": "string", "default": "{}"},
        {"name": "shapes_json", "type": "string", "default": "{}"},
        {"name": "mapping_json", "type": "string", "default": "{}"},
        {"name": "edges_json", "type": "string", "default": "[]"},
        {"name": "opts_json", "type": "string", "default": "{}"},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "required": True},
        {"name": "mode", "type": "string"},
        {"name": "verdict", "type": "string"},
        {"name": "counts", "type": "object"},
        {"name": "rows", "type": "list"},
        {"name": "adherence", "type": "string"},
        {"name": "first_divergence", "type": "string"},
        {"name": "redo_queue", "type": "string"},
        {"name": "remaining_steps", "type": "string"},
        {"name": "report", "type": "string"},
        {"name": "passed", "type": "boolean"},
        {"name": "breaking", "type": "boolean"},
        {"name": "resolved_params", "type": "string"},
        {"name": "valid", "type": "boolean"},
        {"name": "trustworthy", "type": "boolean"},
        {"name": "truncated", "type": "boolean"},
        {"name": "error", "type": "string"},
    ],
}
```

Budget accounting (binding, mirrors `scripts/bloat_check.py`):
modes = `len(mode.enum)` = **8 ≤ 8**; params = **14 ≤ 14**; handler target
**< 900 LOC** (one shared plan/step comparison walker + one observed-vs-
expected shape scorer, no per-mode re-implemented walkers); interface ≤
**50 lines per mode** via `apps/_lib/interface` (`_INTERFACE_MAX_LINES=50`, one
compact line per output); no third-party imports (stdlib + `requirements.txt`
only); deletions **9 ≥ 2**, catalog net **9 deleted − 1 created = 8 ≥ 1**.

`shapes_json` carries `{baseline, observed}` for `shape` (`op ∈ {observe,list,
get,diff,suggest}`); `opts_json` consolidates tolerance/match-mode/target-field
knobs and the report/handoff hints; `plan_json`/`actual_json`/`goal_json`/
`trace_json` carry the four same-shaped tables the original pipeline pasted
between tabs.

### 2.2 Per-mode user-visible capability (why not just a handoff sketch)

| Mode (folds) | Thing the agent could NOT do before |
|---|---|
| `check` (step_check) | Get a pass/fail verdict on one live step result (required/forbidden/non-empty keys, types, rules) — a bad result is caught before the next step consumes it |
| `drift` (plan_drift) | Get plan-vs-actual adherence (`matched/out_of_order/skipped/added` + `first_divergence`) — a run that "succeeded" by skipping steps is reported as drifted |
| `diagnose` (criterion_trace) | Get each unmet criterion's owning step plus an ordered `redo_queue` — a failed run yields the exact repair steps instead of a full replay |
| `replan` (replan) | Get a fresh remaining-steps plan keeping completed work and replacing failed steps — the remainder is written from the goal, not improvised |
| `report` (run_report) | Get the human-readable retrospective (verdict, trust, gaps, cost) with repair/recipe handoffs — a run ends in one verdict, not a pile of tabs |
| `bridge` (param_bridge) | Get a nested output object mapped into the next app's params with coercion, defaults and a `valid` flag — mis-shaped handoffs fail at the bridge, not mid-run |
| `shape` (contract_ledger + contract_diff) | Get observed I/O shapes recorded AND baseline-vs-observed drift flagged (`breaking` + score) — a dropped/retyped key is caught before `{{label.field}}` tokens break |
| `lineage` (value_provenance) | Get each delivered field traced to its origin with unbound/stale/untrusted flags and a `trustworthy` verdict — a tainted value no longer ships as confidently as a verified one |

## 3. Deletion list

Delete these 9 app dirs on implementation (handler + manifest each):
`apps/step_check/`, `apps/plan_drift/`, `apps/criterion_trace/`,
`apps/replan/`, `apps/run_report/`, `apps/param_bridge/`,
`apps/contract_ledger/`, `apps/contract_diff/`, `apps/value_provenance/`.
Single survivor: `apps/run_diagnose/` (`manifest.py` + `handler.py` per §2).

## 4. Migration notes

- SPLIT of the superseded 23-mode `proposals/merge/run_control.md` (original
  sketch exceeded bloat budgets). The run-memory/governance half folds under
  SPLIT A `proposals/merge/run_control.md` — `trace/budget/checkpoint/memo/
  recover/safety/undo`; the control-flow/planning half under SPLIT C
  `proposals/merge/run_compose.md` — `route/merge/repeat/capture/match/
  select/decompose/plan`. Do not re-add those as modes here.
- `goal_gate` shapes consumed here (`criterion_trace` links, `run_report`
  criteria, `replan` gaps) re-point at `plan_validate` `outcome`-mode
  snapshots (see `proposals/merge/preflight.md` §4); the criterion condition
  vocabulary is unchanged.
- `value_provenance` was listed stale/unbuilt in `queues/media.md` but is
  built (`apps/value_provenance/`); flip that queue line at implementation time,
  then delete the dir on merge.
- Cross-survivor handoffs (re-point at implementation time): `diagnose`
  `redo_queue` → `run_control` `recover` params; `replan` `remaining_steps` →
  `plan_validate` `shape` mode; `shape`/`lineage` report shapes → preflight
  `join`. No classifier is duplicated across survivors.
- Existing handoffs that name deleted app_ids (`param_bridge` next params,
  `contract_diff` breaking hints, `value_provenance` trust hints) must be
  re-pointed at `run_diagnose` mode params at implementation time.
- No `_lib` changes in this SPEC; if the implementer finds a shared comparison
  walker or token matcher across modes, file `proposals/_lib-requests.md`
  (gate owns `_lib`).

## 5. Simulator checks (run at implementation time, agent.md binding)

Observe, don't assert — one smoke per bullet via `tests/sim_observe.py`
semantics (open → execute → READ full context):
1. Manifest parses (`check_manifest` clean); interface renders ≤50 lines.
2. One smoke per mode (8): `check` on a result missing a required key
   (`passed=false`, key named); `drift` on a skipped step (`drifted`,
   `first_divergence`); `diagnose` on an unmet criterion (`redo_queue` names
   the step); `replan` on a failed step (remaining plan keeps completed work);
   `report` on a mixed run (verdict + gaps); `bridge` on a nested output
   (coerced params + `valid`); `shape` observe→diff on a dropped key
   (`breaking=true`); `lineage` trace on an untrusted origin
   (`trustworthy=false`).
3. Chain proof: `check` → `drift` → `diagnose` → `replan` → `report` pastes
   must all `success=True` using only the previous mode's outputs (no
   hand-written JSON).
4. Separation proof: a skipped-step run reports `drifted`, never `delivered`;
   a dropped-key shape reports `breaking=true`, never `passed`.
5. Caps proof: oversized input sets `truncated=true` in every mode; empty
   plan/goal/shape is a clean error, never an empty pass.
6. Drift proof: simulator `_dispatch` accepts exactly what production
   `AgentRunner` accepts for the enriched manifest (agent.md §3 binding).
