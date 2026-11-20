# MERGE SPEC — `preflight` cluster, SPLIT C (`launch_decision` survivor)

Status: IMPLEMENTED — survivor `apps/launch_decision/` built (3 modes
outcome/score/join over one shared row-normalizer → verdict fold and one
launch-decision joiner); folded `goal_gate` / `change_scorecard` deleted and the
queued `launch_gate` folded as `join` mode. Bloat gate PASS (modes 3<=8,
params 12<=14, handler 827<=900 LOC, stdlib-only, deleted 2>=2, net +1);
simulator smoke per mode observed in `tests/sim_observe.py`.
SPLIT C of the original 9-mode `preflight` cluster SPEC (split 2026-11-20:
the original sketch exceeded bloat budgets — 9 modes > 8, 35 params > 14,
handler > 900 LOC estimated). This slice owns the **decision primitive**:
score acceptance criteria, normalize dev-gate flags, and fold every upstream
lens report into one `go|conditional|no-go` launch decision. It absorbs the
queued, never-built `launch_gate` (`proposals/launch_gate/SPEC.md`) as the
`join` mode. The step-list front end is SPLIT A:
`proposals/merge/preflight.md` (survivor `apps/plan_validate/`, modes
`shape|order|waves`). The pre-launch binding half is SPLIT B:
`proposals/merge/plan_rehearsal.md` (survivor `apps/plan_rehearsal/`, modes
`readiness|dryrun|policy`). Do NOT implement this file together with SPLIT A
or SPLIT B — each split is an independent SPEC with its own survivor,
deletion list and commit.
Scope: 2 live apps + 1 queued proposal folded as modes of ONE survivor
`apps/launch_decision/`.

## 1. Overlap table

All refs are `apps/<id>/manifest.py` + `apps/<id>/handler.py` (header
docstrings confirm the behavior; original overlap rows from the superseded
9-mode SPEC, rows 7/8/9).

| Apps (overlap group) | Duplicated behavior | File refs |
|---|---|---|
| goal_gate, change_scorecard | Same aggregation engine over different rows: normalize many signals to per-row verdicts, emit counts + a boolean gate flag + a `score` + a failing-ids list + a next-action hint (`goal_gate`: `met/unmet/unknown`, `done`, `score`, `unmet`, `next_hint`; `change_scorecard`: `pass/fail/unknown` rows, `ready`, `score`, `blocking`, `git_hint`). Criteria scoring and gate-flag scoring are one scoreboard with two row sources | `apps/goal_gate/manifest.py`, `apps/change_scorecard/manifest.py` |
| plan_validate, plan_readiness, plan_dryrun, plan_policy_gate, step_orderer, parallel_planner, goal_gate, change_scorecard | Every app emits its own boolean gate verdict under a different name (`valid`, `ready`, `dry_ok`, `permitted`, `ready`, `done`, `ready`) on incomparable scales. No single "should I launch this?" decision exists, so the agent opens 5–7 tabs and re-combines verdicts by eye each turn — and a single red verdict is lost in the noise | all eight `apps/<id>/manifest.py` outputs |
| launch_gate (queued, `proposals/launch_gate/SPEC.md`) | Accepted 2026-11-19, queued in `queues/media.md`, NOT built. Deterministic offline pre-launch verdict joiner: normalize readiness/dryrun/policy/effect/provenance/budget reports to `pass\|warn\|block\|missing\|unknown` and emit one `go\|conditional\|no-go` decision with `blocking`/`warnings`/`missing` rows. This is the missing join for ALL of the above — folded as a mode, NOT a 9th app | `proposals/launch_gate/SPEC.md` |

## 2. Survivor design — one app: `launch_decision` (SPLIT C)

One tab-state, offline, read-only app (never executes steps, no writes, no
network). The `mode` param selects the decision lens; every mode keeps its
current input/output contract (params/outputs below are the union of the two
existing manifests plus the queued `launch_gate` sketch, namespaced per mode
where they clash, consolidated to ≤14 params).
`goal_gate` state (`set`/`capture` named goals + snapshots via `op`) is the
only tab-state; `score`/`join` stay stateless. Extension-only: imports
`core.app.app_manager.AppHandler` + `apps/_lib.*` only; stdlib `json/re`; no
execution, no writes, no network.

### 2.1 Enriched manifest sketch

```python
MANIFEST = {
    "app_id": "launch_decision",
    "name": "Launch Decision",
    "description": (
        "Unified pre-launch decision for composed runs: one mode param selects "
        "outcome/score/join. outcome scores acceptance criteria against captured "
        "snapshots; score normalizes dev-gate flags to a blocking list; join folds "
        "all upstream lens reports into one go|conditional|no-go with owning rows. "
        "Absorbs the queued launch_gate as join mode. Stdlib, tab-state, no I/O."
    ),
    "parameters": [
        {"name": "mode", "type": "string", "required": True, "enum": [
            "outcome", "score", "join"]},
        {"name": "op", "type": "string", "default": "run",
         "enum": ["run", "list", "clear"]},
        {"name": "state_json", "type": "string", "default": ""},
        {"name": "max_rows", "type": "integer", "default": 20},
        {"name": "max_chars", "type": "integer", "default": 300},
        {"name": "agent_id", "type": "string", "default": ""},
        # outcome (goal_gate): acceptance criteria + observations
        {"name": "goal_json", "type": "string", "default": "{}"},
        {"name": "on_unmet", "type": "string", "default": "replan",
         "enum": ["replan", "resume", "refine_question", "report"]},
        # score (change_scorecard): dev-gate flags
        {"name": "results_json", "type": "string", "default": "{}"},
        # join (launch_gate): upstream lens reports
        {"name": "reports_json", "type": "string", "default": "{}"},
        {"name": "strict", "type": "boolean", "default": True},
        {"name": "allow_conditional", "type": "boolean", "default": True},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "required": True},
        {"name": "mode", "type": "string"},
        {"name": "done", "type": "boolean"},
        {"name": "ready", "type": "boolean"},
        {"name": "verdict", "type": "string"},
        {"name": "score", "type": "string"},
        {"name": "counts", "type": "object"},
        {"name": "unmet", "type": "list"},
        {"name": "blocking", "type": "list"},
        {"name": "warnings", "type": "list"},
        {"name": "missing", "type": "list"},
        {"name": "next_hint", "type": "string"},
        {"name": "workflow_hint", "type": "string"},
        {"name": "task_hint", "type": "string"},
        {"name": "notify_hint", "type": "string"},
        {"name": "truncated", "type": "boolean"},
        {"name": "error", "type": "string"},
    ],
}
```

Budget accounting (binding, mirrors `scripts/bloat_check.py`):
modes = `len(mode.enum)` = **3 ≤ 8** (largest enum anywhere is `on_unmet`
= 4, still ≤ 8); params = **12 ≤ 14**; handler target **< 900 LOC** (one
shared row-normalizer → verdict fold for `outcome`/`score`, one join verdict
joiner; no per-mode re-implemented scorers); interface ≤ **50 lines per mode**
via `apps/_lib/interface` (one compact line per output); no third-party
imports (stdlib + `requirements.txt` only); deletions **2 ≥ 2**, catalog net
**2 deleted − 1 created = 1 ≥ 1**.

`goal_json` consolidates `goal` + `observations`; `results_json`
consolidates `results` + `gates` + `required` with unchanged semantics. The
condition vocabulary (`eq|ne|contains|gt|lt|exists|non_empty|count_at_least`)
and the verdict vocabulary (`pass|warn|block|missing|unknown`) are unchanged.

### 2.2 Join semantics (binding, from `proposals/launch_gate/SPEC.md`)

`join` mode normalizes each supplied report (any subset of SPLIT A `shape`/
`order`/`waves`, SPLIT B `readiness`/`dryrun`/`policy`, plus `outcome`/`score`
snapshots and `run_control` `safety`/`budget`/`lineage` shapes) to a fixed
`pass|warn|block|missing|unknown` verdict, then emits one
`go|conditional|no-go` decision with `blocking`/`warnings`/`missing` rows
each naming the owning step/app. `strict=true` (default): a missing required
report blocks — absence is never a pass. `workflow_hint` is populated ONLY on
`go`.

### 2.3 Per-mode user-visible capability (why not just a handoff sketch)

| Mode (folds) | Thing the agent could NOT do before |
|---|---|
| `outcome` (goal_gate) | Set acceptance criteria, capture observation snapshots, and get a `done` scoreboard with `unmet` ids and a next action — "did the run meet its goal" is scored, not guessed |
| `score` (change_scorecard) | Get finished dev-gate flags normalized to `pass/fail/unknown` with a `blocking` list in fix priority — the commit/no-commit call is one flag, not 8 tabs |
| `join` (launch_gate) | Get the single `go|conditional|no-go` launch decision joining all upstream lenses with blocking rows naming the owning step — one gate answers "should I launch this?" |

## 3. Deletion list

Delete these 2 app dirs on implementation (handler + manifest each):
`apps/goal_gate/`, `apps/change_scorecard/`.
Single survivor: `apps/launch_decision/` (`manifest.py` + `handler.py` per §2).
The queued `launch_gate` proposal is folded as `join` mode, NOT built as a
separate app dir.

KEEP as-is (out of scope, do not merge): all apps owned by SPLIT A
(`plan_validate` survivor, `step_orderer`, `parallel_planner`) and SPLIT B
(`plan_readiness`/`plan_dryrun`/`plan_policy_gate`), plus `workflow/`,
`handoff_card/`, `recipe_book/`, `value_provenance/` (value-lineage feeds
`join` as a report shape but folds into run_control, NOT here).

## 4. Migration notes

- SPLIT of the superseded 9-mode `preflight` SPEC. The step-list front end
  folded under SPLIT A `proposals/merge/preflight.md` — `shape/order/waves`;
  the pre-launch binding half under SPLIT B
  `proposals/merge/plan_rehearsal.md` — `readiness/dryrun/policy`; do not
  re-add those as modes here.
- Mark `proposals/launch_gate/SPEC.md` **superseded-by-merge**: fold its
  manifest sketch (`eval|list|clear` → `op`, `reports_json`, `strict`,
  `allow_conditional`, verdict normalization, `go|conditional|no-go`
  decision, handoff hints) into `launch_decision` `join` mode. Remove the
  `launch_gate` entry from `queues/media.md` (ideate/gate action at
  implementation time); NEVER build `launch_gate` as a separate app.
- `plan_policy_gate.eval`'s optional `effect_audit` report input becomes the
  `run_control` `safety`-mode shape (fixed effect classes + point of no
  return); `join` mode accepts the same shape. No classifier is reimplemented
  here.
- `goal_gate` consumers (`run_report`, `criterion_trace`, `join` mode)
  re-point at `launch_decision` `outcome`-mode snapshots (`goal_state` /
  `observations_state`); the condition vocabulary is unchanged.
- `change_scorecard`'s extraction table (gate-name → pass/fail) moves verbatim
  into `score` mode; its `commit_message` / `git` / `read_from_file` hints
  become `score`-mode outputs.
- No `_lib` changes in this SPEC; if the implementer finds duplicated
  row-normalizer / verdict-fold code across modes, file
  `proposals/_lib-requests.md` (gate owns `_lib`).

## 5. Simulator checks (run at implementation time, agent.md binding)

Observe, don't assert — one smoke per bullet via `tests/sim_observe.py`
semantics (open → execute → READ full context):
1. Manifest parses (`check_manifest` clean); interface renders ≤50 lines.
2. One smoke per mode (3): `outcome` on set→capture→eval with one unmet
   criterion (`done=false`, `unmet` id); `score` on mixed gate flags
   (`blocking` names the red gate); `join` on mixed reports (single
   `go|conditional|no-go` with owning step/app per row).
3. Handoff paste proof: paste `join`-mode `workflow_hint` (on `go`) into
   `workflow`; must fan out. Paste `outcome`-mode `next_hint` on unmet into
   the named app; must `success=True`.
4. Join proof: same plan through all 8 upstream lens modes (SPLIT A + SPLIT
   B + `outcome`/`score`), then `join` — one red lens yields no-go with
   exactly that lens's rows in `blocking`; absent required report with
   `strict=true` yields no-go (`missing` names it), never a silent pass.
5. Caps proof: oversized input sets `truncated=true`; empty steps is a clean
   error, never an empty pass.
6. Drift proof: simulator `_dispatch` accepts exactly what production
   `AgentRunner` accepts for the enriched manifest (agent.md §3 binding).
