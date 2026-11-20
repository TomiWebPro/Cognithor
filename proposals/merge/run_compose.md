# MERGE SPEC — `run_control` cluster, SPLIT C (`run_compose` survivor)

Status: IMPLEMENTED — survivor `apps/run_compose/` built (8 modes
route/merge/repeat/capture/match/select/decompose/plan over one condition
evaluator, one conflict resolver, one token-overlap scorer and one tab-state
engine; folded `apps/branch_gate/`, `apps/branch_merge/`, `apps/loop_control/`,
`apps/recipe_capture/`, `apps/recipe_match/`, `apps/capability_match/`,
`apps/goal_decompose/` and `apps/task_board/` deleted). Bloat gate PASS (modes
8<=8, params 13<=14, handler 795<=900 LOC, interface <=50 lines/mode,
stdlib+requirements only, deleted 8>=2, net 8 deleted - 1 created = 7>=1
decrease); simulator smoke per mode observed in `tests/sim_observe.py` (route
set+eval, merge conflict audit, repeat start+step, capture tokenized steps,
match ranked recipe, select shortlist + dept-phased skeleton, decompose
sub-goals + criteria, plan add/done; chain paste, caps, empty goal/catalog and
unknown-mode clean errors, 50-line interface budget). No new app dirs;
P2/waste issues untouched.
SPLIT C of the original 23-mode `run_control` cluster SPEC (split 2026-11-20:
the original sketch exceeded bloat budgets — 23 modes > 8, 50 params > 14,
handler > 900 LOC estimated). The control-flow + planning-front-end half of the
original cluster is this file. The run-memory + governance half is SPLIT A:
`proposals/merge/run_control.md` (survivor `apps/run_control/`, modes
`trace|budget|checkpoint|memo|recover|safety|undo`). The diagnose / shape half
is SPLIT B: `proposals/merge/run_diagnose.md` (survivor `apps/run_diagnose/`,
modes `check|drift|diagnose|replan|report|bridge|shape|lineage`). Do NOT
implement this file together with SPLIT A or SPLIT B — each split is an
independent SPEC with its own survivor, deletion list and commit.
Scope: 8 live apps folded as modes of ONE survivor `apps/run_compose/`.

## 1. Overlap table

All refs are `apps/<id>/manifest.py` + `apps/<id>/handler.py` (header
docstrings confirm the behavior; rows from the superseded 23-mode SPEC that
belong to this half).

| Apps (overlap group) | Duplicated behavior | File refs |
|---|---|---|
| branch_gate, branch_merge, loop_control | The if/else, join and for/while of one control surface over the same condition vocabulary (`eq/ne/contains/gt/lt/exists`): `eval` → first matching branch's `{app_id, params}`; reconcile branch values by `all_agree/majority/first_success/...`; `start/step` until stop condition or cap. Route → repeat → reconcile is one loop construct | `apps/branch_gate/manifest.py`, `apps/branch_merge/manifest.py`, `apps/loop_control/manifest.py` |
| goal_decompose, capability_match, recipe_match, recipe_capture, task_board | The front-end planning chain currently five apps: goal → sub-goals + criteria (`goal_decompose`, goal_gate vocabulary), goal → app shortlist (`capability_match`, token overlap + dept-phased skeleton), goal → saved-recipe rank (`recipe_match`), run → reusable recipe (`recipe_capture`, tokenizes params to `{{label.field}}`), checklist with progress (`task_board`). Decompose → select → match → capture → track is one planning loop | `apps/goal_decompose/manifest.py`, `apps/capability_match/manifest.py`, `apps/recipe_match/manifest.py`, `apps/recipe_capture/manifest.py`, `apps/task_board/manifest.py` |
| all 8 modes | Every app emits its own verdict under a different name (`matched`, `agreed`, `done`, `ready`, `skeleton`, `ranked`, `progress`). No two flags are comparable, so the agent re-derives "what branch / what plan / what progress" from a pile of tabs every turn | all 8 `apps/<id>/manifest.py` outputs |

## 2. Survivor design — one app: `run_compose` (SPLIT C)

One tab-state, offline, read-only app (never executes branches or recipes).
The `mode` param selects the step; every mode keeps its current input/output
contract (params/outputs below are the union of the existing manifests,
namespaced per mode where they clash, consolidated to ≤14 params).
Extension-only: imports `core.app.app_manager.AppHandler` + `apps/_lib.*`
only; stdlib `json/re/collections`; no execution, no writes, no network. Every
mode is a stateless compositional lens over explicit JSON; `state_json` seeds/
transplants the checklist/loop snapshot for the offline path.

### 2.1 Enriched manifest sketch

```python
MANIFEST = {
    "app_id": "run_compose",
    "name": "Run Compose",
    "description": (
        "Compose a run without executing it: one mode param selects route/"
        "merge/repeat/capture/match/select/decompose/plan steps over live "
        "conditions, branch values, recipes, an app catalog or a goal. "
        "Branches emit ready params, recipes are tokenized, plans are "
        "shortlisted from real apps, and goals become criteria. Stdlib, "
        "tab-state, no I/O."
    ),
    "parameters": [
        {"name": "mode", "type": "string", "required": True, "enum": [
            "route", "merge", "repeat", "capture", "match", "select",
            "decompose", "plan"]},
        {"name": "op", "type": "string", "default": "run"},
        {"name": "max_rows", "type": "integer", "default": 20},
        {"name": "max_chars", "type": "integer", "default": 300},
        {"name": "state_json", "type": "string", "default": ""},
        # control: route / merge / repeat
        {"name": "conditions", "type": "list"},
        {"name": "branches", "type": "list"},
        {"name": "context", "type": "object"},
        {"name": "strategy", "type": "string", "default": "all_agree"},
        {"name": "loop", "type": "object"},
        # planning: capture / match / select / decompose / plan
        {"name": "recipes", "type": "string", "default": "[]"},
        {"name": "catalog_json", "type": "string", "default": "[]"},
        {"name": "tasks", "type": "string", "default": "[]"},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "required": True},
        {"name": "mode", "type": "string"},
        {"name": "verdict", "type": "string"},
        {"name": "counts", "type": "object"},
        {"name": "rows", "type": "list"},
        {"name": "branch_params", "type": "string"},
        {"name": "merged_json", "type": "string"},
        {"name": "conflict_audit", "type": "string"},
        {"name": "next_params", "type": "string"},
        {"name": "recipe_steps", "type": "string"},
        {"name": "shortlist", "type": "list"},
        {"name": "skeleton", "type": "string"},
        {"name": "subgoals", "type": "string"},
        {"name": "criteria", "type": "string"},
        {"name": "progress", "type": "string"},
        {"name": "truncated", "type": "boolean"},
        {"name": "error", "type": "string"},
    ],
}
```

Budget accounting (binding, mirrors `scripts/bloat_check.py`):
modes = `len(mode.enum)` = **8 ≤ 8**; params = **13 ≤ 14**; handler target
**< 900 LOC** (one shared condition/value matcher + one token-overlap planner
core, no per-mode re-implemented walkers); interface ≤ **50 lines per mode** via
`apps/_lib/interface` (`_INTERFACE_MAX_LINES=50`, one compact line per output);
no third-party imports (stdlib + `requirements.txt` only); deletions **8 ≥ 2**,
catalog net **8 deleted − 1 created = 7 ≥ 1**.

`context` carries the singular goal/task for `match`/`select`/`decompose` plus
the live values `route`/`repeat` evaluate; `tasks` carries the checklist rows
(`op ∈ {add,done,remove,clear}`) so `plan` progress is tab-state. No classifier
is reimplemented per mode.

### 2.2 Per-mode user-visible capability (why not just a handoff sketch)

| Mode (folds) | Thing the agent could NOT do before |
|---|---|
| `route` (branch_gate) | Get the first matching branch's `{app_id, params}` for live data — recipes branch on values instead of running linear |
| `merge` (branch_merge) | Get conflicting branch values reconciled to one map with a conflict audit trail — the last writer no longer wins silently |
| `repeat` (loop_control) | Get the next pass's params with the iteration bound in, or `done` — retry/iterate over produced data instead of hand-unrolling |
| `capture` (recipe_capture) | Get a successful run turned into a `recipe_book`-shaped step list with `{{label.field}}` tokenization — a proven run becomes reusable without re-authoring |
| `match` (recipe_match) | Get saved recipes ranked against a goal with reasons and gaps — the fitting recipe is found instead of rebuilt from scratch |
| `select` (capability_match) | Get the app catalog shortlisted to a goal with a dept-phased step skeleton — the plan starts from existing apps instead of memory |
| `decompose` (goal_decompose) | Get a free-text goal compiled to ordered sub-goals + measurable criteria in gate vocabulary — "done" is defined before anything runs |
| `plan` (task_board) | Get the checklist with live progress (add/done/remove/clear) — completion is tracked in one place |

## 3. Deletion list

Delete these 8 app dirs on implementation (handler + manifest each):
`apps/branch_gate/`, `apps/branch_merge/`, `apps/loop_control/`,
`apps/recipe_capture/`, `apps/recipe_match/`, `apps/capability_match/`,
`apps/goal_decompose/`, `apps/task_board/`.
Single survivor: `apps/run_compose/` (`manifest.py` + `handler.py` per §2).

## 4. Migration notes

- SPLIT of the superseded 23-mode `proposals/merge/run_control.md` (original
  sketch exceeded bloat budgets). The run-memory/governance half folds under
  SPLIT A `proposals/merge/run_control.md` — `trace/budget/checkpoint/memo/
  recover/safety/undo`; the diagnose/shape half under SPLIT B
  `proposals/merge/run_diagnose.md` — `check/drift/diagnose/replan/report/
  bridge/shape/lineage`. Do not re-add those as modes here.
- KEEP as-is (out of scope, primitives the survivor emits sketches to):
  `apps/workflow/` (the only executor), `apps/handoff_card/` (named-value
  store), `apps/recipe_book/` (recipe storage), `apps/stage_digest/` and
  `apps/data_join/` (snapshot / row-set join primitives). `capture`/`match`
  emit `recipe_book.save` sketches; the survivor never stores recipes itself.
- `loop_control`/`branch_gate` live-tab reads (allowlisted `_lib/tabs.py` or
  explicit `context`) become `repeat`/`route` `context` inputs; semantics
  unchanged.
- Cross-survivor handoffs (re-point at implementation time): `decompose`
  criteria → `plan_validate` `outcome` mode; `capture` recipe steps →
  `recipe_book.save`; `route`/`repeat` branch params → any downstream app.
  No classifier is duplicated across survivors.
- Existing handoffs that name deleted app_ids (`branch_gate` branch params,
  `branch_merge` merge hints, `loop_control` next params, `recipe_capture`/
  `recipe_match` recipe params, `capability_match` skeleton hints,
  `goal_decompose` criteria, `task_board` progress) must be re-pointed at
  `run_compose` mode params at implementation time.
- No `_lib` changes in this SPEC; if the implementer finds duplicated
  token-overlap or condition-match code across modes, file
  `proposals/_lib-requests.md` (gate owns `_lib`).

## 5. Simulator checks (run at implementation time, agent.md binding)

Observe, don't assert — one smoke per bullet via `tests/sim_observe.py`
semantics (open → execute → READ full context):
1. Manifest parses (`check_manifest` clean); interface renders ≤50 lines.
2. One smoke per mode (8): `route` on a matching condition (branch params
   emitted); `merge` on conflicting branch values (audit trail, one map);
   `repeat` to stop condition (`done`, iteration bound in); `capture` on a run
   report (recipe steps with `{{refs}}`); `match` on a goal (ranked recipe with
   reason); `select` on a goal (shortlist + skeleton); `decompose` on a goal
   (sub-goals + measurable criteria); `plan` add→done (progress updates).
3. Chain proof: `decompose` → `select` → `match` → `capture` → `plan` pastes
   must all `success=True` using only the previous mode's outputs (no
   hand-written JSON).
4. KEEP proof: `capture` emits a `recipe_book.save` sketch that persists;
   `workflow` fan-out from a `route` sketch fans out (survivor never executes).
5. Caps proof: oversized input sets `truncated=true` in every mode; empty
   goal/conditions/catalog is a clean error, never an empty pass.
6. Drift proof: simulator `_dispatch` accepts exactly what production
   `AgentRunner` accepts for the enriched manifest (agent.md §3 binding).
