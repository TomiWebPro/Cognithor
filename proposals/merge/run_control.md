# MERGE SPEC — `run_control` cluster, SPLIT A (`run_control` survivor)

Status: IMPLEMENTED — survivor `apps/run_control/` built (7 modes trace/budget/
checkpoint/memo/recover/safety/undo over one shared run-memory ledger + one
spend/replay classifier core); folded `run_log` / `run_budget` /
`run_checkpoint` / `step_memo` / `failure_recovery` / `effect_audit` /
`rollback_plan` deleted. Bloat gate PASS (modes 7<=8, params 13<=14, handler
678<=900 LOC, stdlib-only, deleted 7>=2, net 7 deleted - 1 created = 6>=1);
simulator smoke per mode observed in `tests/sim_observe.py`, interface <=50
lines per mode.
SPLIT A of the original 23-mode `run_control` cluster SPEC (split 2026-11-20:
the original sketch exceeded bloat budgets — 23 modes > 8, 50 params > 14,
handler > 900 LOC estimated across per-mode walkers). The run-memory +
recovery-governance half of the original cluster is this file. The diagnose /
shape half is SPLIT B: `proposals/merge/run_diagnose.md` (survivor
`apps/run_diagnose/`, modes
`check|drift|diagnose|replan|report|bridge|shape|lineage`). The control-flow +
planning half is SPLIT C: `proposals/merge/run_compose.md` (survivor
`apps/run_compose/`, modes
`route|merge|repeat|capture|match|select|decompose|plan`). Do NOT implement this
file together with SPLIT B or SPLIT C — each split is an independent SPEC with
its own survivor, deletion list and commit.
Scope: 7 live apps folded as modes of ONE survivor `apps/run_control/`.

## 1. Overlap table

All refs are `apps/<id>/manifest.py` + `apps/<id>/handler.py` (header
docstrings confirm the behavior; rows from the superseded 23-mode SPEC that
belong to this half).

| Apps (overlap group) | Duplicated behavior | File refs |
|---|---|---|
| run_log, run_checkpoint, step_memo | Three answers to "don't redo this": an append-only step trace (`start/record/finish/report`), a completed-ids resume ledger (`save/list/resume` diffing completed vs current steps), and a `(app_id, canonical params)` → result-field snapshot store with hit/miss accounting. Resume-by-id and reuse-by-value are two lookups over one run memory | `apps/run_log/manifest.py`, `apps/run_checkpoint/manifest.py`, `apps/step_memo/manifest.py` |
| run_budget, failure_recovery, effect_audit, rollback_plan | One "what now after failure/spend" decision split four ways: spend ledger (`define/charge/observe`, `within_budget`/`halt`), retry policy (`decide` → retry/fallback/skip/abort), replay-safety classes (`read_only/guarded_write/external_effect/irreversible` + point of no return), compensation order (`fail_at` + undo steps). Recovery consumes budget + effect classes today via pasted shapes — four tabs for one call | `apps/run_budget/manifest.py`, `apps/failure_recovery/manifest.py`, `apps/effect_audit/manifest.py`, `apps/rollback_plan/manifest.py` |
| all 7 modes | Every app emits its own run-health verdict under a different name (`ok/fail/skip`, `done`, `within_budget/halted`, `clean`). No two flags are comparable, so the agent re-derives "is this run healthy / resumable / safe to replay" from a pile of tabs every turn | all 7 `apps/<id>/manifest.py` outputs |

## 2. Survivor design — one app: `run_control` (SPLIT A)

One tab-state, offline, read-only app (never executes steps or writes outside
its own tab). The `mode` param selects the lens; every mode keeps its current
input/output contract (params/outputs below are the union of the existing
manifests, namespaced per mode where they clash, consolidated to ≤14 params).
Extension-only: imports `core.app.app_manager.AppHandler` + `apps/_lib.*`
only; stdlib `json/re/collections/hashlib`; no execution, no writes outside
own tab, no network. Per-run ledgers are tab-state (the `run_log` /
`run_checkpoint` / `failure_recovery` pattern); `state_json` seeds/transplants
for the offline path.

### 2.1 Enriched manifest sketch

```python
MANIFEST = {
    "app_id": "run_control",
    "name": "Run Control",
    "description": (
        "Run-memory + recovery governor for composed runs: one mode param "
        "selects trace/budget/checkpoint/memo/recover/safety/undo lenses. "
        "Trace is read not reconstructed, spend is governed by a halt signal, "
        "halted runs resume at the first uncompleted step, repeat work returns "
        "cached results, and replay stops duplicating side effects. Stdlib, "
        "tab-state, no I/O."
    ),
    "parameters": [
        {"name": "mode", "type": "string", "required": True, "enum": [
            "trace", "budget", "checkpoint", "memo", "recover", "safety",
            "undo"]},
        {"name": "op", "type": "string", "default": "run"},
        {"name": "run_id", "type": "string", "default": "default"},
        {"name": "state_json", "type": "string", "default": ""},
        {"name": "max_rows", "type": "integer", "default": 20},
        {"name": "max_chars", "type": "integer", "default": 300},
        # run-memory: trace / checkpoint / memo
        {"name": "goal", "type": "string", "default": ""},
        {"name": "steps_json", "type": "string", "default": "[]"},
        {"name": "completed_json", "type": "string", "default": "[]"},
        {"name": "app_id", "type": "string", "default": ""},
        {"name": "result_json", "type": "string", "default": "{}"},
        # governance: budget / recover / safety / undo (JSON-encoded knobs)
        {"name": "limits_json", "type": "string", "default": "{}"},
        {"name": "policy_json", "type": "string", "default": "{}"},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "required": True},
        {"name": "mode", "type": "string"},
        {"name": "verdict", "type": "string"},
        {"name": "counts", "type": "object"},
        {"name": "rows", "type": "list"},
        {"name": "trace", "type": "string"},
        {"name": "failure_list", "type": "list"},
        {"name": "resume_params", "type": "string"},
        {"name": "cached_result", "type": "string"},
        {"name": "hit", "type": "boolean"},
        {"name": "within_budget", "type": "boolean"},
        {"name": "halted", "type": "boolean"},
        {"name": "action", "type": "string"},
        {"name": "effect_class", "type": "string"},
        {"name": "point_of_no_return", "type": "string"},
        {"name": "undo_steps", "type": "string"},
        {"name": "truncated", "type": "boolean"},
        {"name": "error", "type": "string"},
    ],
}
```

Budget accounting (binding, mirrors `scripts/bloat_check.py`):
modes = `len(mode.enum)` = **7 ≤ 8**; params = **13 ≤ 14**; handler target
**< 900 LOC** (one shared run-memory ledger + one spend/replay classifier core,
no per-mode re-implemented walkers); interface ≤ **50 lines per mode** via
`apps/_lib/interface` (`_INTERFACE_MAX_LINES=50`, one compact line per output);
no third-party imports (stdlib + `requirements.txt` only); deletions **7 ≥ 2**,
catalog net **7 deleted − 1 created = 6 ≥ 1**.

`limits_json` consolidates budget limits + the current charge unchanged;
`policy_json` consolidates the retry policy, effect/undo tables, `attempt` and
`error_kind`; `steps_json` carries step/app/status/summary rows so `trace`,
`checkpoint` and `memo` share one row shape.

### 2.2 Per-mode user-visible capability (why not just a handoff sketch)

| Mode (folds) | Thing the agent could NOT do before |
|---|---|
| `trace` (run_log) | Get the ordered step→status→summary story of a run with a failure list — "what happened?" is read, not reconstructed from partial tabs |
| `budget` (run_budget) | Get used/limit/remaining per resource with a `halt` signal — spend across a whole run is governed instead of burning until the context floods |
| `checkpoint` (run_checkpoint) | Get the first uncompleted step as paste-ready params after an interruption — a halted run resumes instead of restarting from step 1 |
| `memo` (step_memo) | Get a cached result-field snapshot for identical `(app, params)` with hit/miss accounting — repeat steps return values instead of re-running |
| `recover` (failure_recovery) | Get retry/fallback/skip/abort for a failed step with backoff and ready params — recovery follows a recorded policy instead of an improvised retry |
| `safety` (effect_audit) | Get per-step `read_only/guarded_write/external_effect/irreversible` classes with the point of no return — replay/resume stops duplicating side effects |
| `undo` (rollback_plan) | Get the ordered compensation steps for a step list with a `fail_at` anchor — undo is computed, not guessed |

## 3. Deletion list

Delete these 7 app dirs on implementation (handler + manifest each):
`apps/run_log/`, `apps/run_budget/`, `apps/run_checkpoint/`, `apps/step_memo/`,
`apps/failure_recovery/`, `apps/effect_audit/`, `apps/rollback_plan/`.
Single survivor: `apps/run_control/` (`manifest.py` + `handler.py` per §2).

## 4. Migration notes

- SPLIT of the superseded 23-mode `proposals/merge/run_control.md` (original
  sketch exceeded bloat budgets). The diagnose/shape half folds under SPLIT B
  `proposals/merge/run_diagnose.md` — `check/drift/diagnose/replan/report/
  bridge/shape/lineage`; the control-flow/planning half under SPLIT C
  `proposals/merge/run_compose.md` — `route/merge/repeat/capture/match/
  select/decompose/plan`. Do not re-add those as modes here.
- `run_log` / `run_budget` were queued proposals when the original sketch was
  written; both are now built (`apps/run_log/`, `apps/run_budget/`) and are
  treated as ordinary folded dirs here — never keep them standalone.
- `plan_policy_gate` (preflight `policy` mode) consumes `safety`-mode shapes
  (fixed effect classes + point of no return); preflight `join` consumes
  `budget` report shapes. No classifier is duplicated across survivors.
- Existing handoffs that name deleted app_ids (`run_checkpoint` resume params,
  `run_budget` halt/hint, `failure_recovery` next_action, `effect_audit`
  safety hint, `rollback_plan` undo params) must be re-pointed at `run_control`
  mode params at implementation time.
- No `_lib` changes in this SPEC; if the implementer finds duplicated
  run-memory / verdict-normalize code across modes, file
  `proposals/_lib-requests.md` (gate owns `_lib`).

## 5. Simulator checks (run at implementation time, agent.md binding)

Observe, don't assert — one smoke per bullet via `tests/sim_observe.py`
semantics (open → execute → READ full context):
1. Manifest parses (`check_manifest` clean); interface renders ≤50 lines.
2. One smoke per mode (7): `trace` start→record(fail)→report (failure named);
   `budget` define→charge-over-limit (`halted`, reason); `checkpoint`
   save→resume (first uncompleted step as params); `memo` put→get (reuse hit,
   no re-run); `recover` on a failed attempt (fallback params + backoff);
   `safety` on an irreversible step (point of no return named); `undo` on a
   committed step list (ordered compensation).
3. Chain proof: `trace` failure_list → `recover` params → `safety` class →
   `undo` steps pastes must all `success=True` using only the previous mode's
   outputs (no hand-written JSON).
4. Caps proof: oversized input sets `truncated=true` in every mode; empty
   run_id/steps is a clean error, never an empty pass.
5. Drift proof: simulator `_dispatch` accepts exactly what production
   `AgentRunner` accepts for the enriched manifest (agent.md §3 binding).
