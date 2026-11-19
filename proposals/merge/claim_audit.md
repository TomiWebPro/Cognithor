# MERGE SPEC — `evidence_synth` cluster, SPLIT C (`claim_audit` survivor)

Status: IMPLEMENTED — survivor `apps/claim_audit/` built (4 modes
drift/challenge/reconcile/recompute over one tolerance-compare core and one
claim-state fold); folded `claim_drift` / `counterevidence_plan` /
`metric_reconcile` / `metric_recompute` deleted. Bloat gate PASS (893 LOC, 12
params, net -3); simulator smoke PASS per mode.
SPLIT C of the original 17-mode `evidence_synth` cluster SPEC (split
2026-11-19: the original sketch exceeded bloat budgets — 17 modes > 8,
14 params at the cap, handler > 900 LOC estimated). This slice owns claim
stability, confirmation-bias challenge and numeric reconciliation: are the
claims still trustworthy across turns, is the evidence set biased toward
confirmation, and do the reported numbers actually match the rows. The
evidence-synthesis half is SPLIT A: `proposals/merge/evidence_synth.md`
(survivor `apps/evidence_synth/`, modes
`extract|locate|verify|notebook|matrix|cluster|verdict|cite`); the loop-control
half is SPLIT B: `proposals/merge/research_loop.md` (survivor
`apps/research_loop/`, modes `intake|plan|fetch|sufficiency|saturation`).
Do NOT implement this file together with SPLIT A or SPLIT B — each split is
an independent SPEC with its own survivor, deletion list and commit.

Scope: 4 live apps folded as modes of ONE survivor `apps/claim_audit/`.

## 1. Overlap table

All refs are `apps/<id>/manifest.py` + `apps/<id>/handler.py` (header
docstrings confirm behavior; overlap rows from the superseded 17-mode SPEC,
row 5 + the claim-stability/bias half of row 6).

| # | Overlap | Apps involved | File refs |
|---|---------|---------------|-----------|
| 1 | **Numeric-evidence split.** `metric_reconcile` groups observations by metric and picks the current value within tolerance; `metric_recompute` recomputes statistics from rows and compares under tolerance. Same tolerance-compare core, different input (given values vs raw rows). | metric_reconcile, metric_recompute | `apps/metric_reconcile/handler.py` (`tolerance`, per-metric rows, `conflicts`) · `apps/metric_recompute/handler.py` (`tolerance` + eq/gte/lte, confirmed/refuted/indeterminate) |
| 2 | **Claim trustworthiness across turns.** `claim_drift` reports stability (flipped/escalated/eroded) + `trustworthy`; `counterevidence_plan` reports confirmation-bias flag + disconfirmation queries. Both answer "can I still trust this claim set, and what would challenge it?" from claims + prior state. | claim_drift, counterevidence_plan | `apps/claim_drift/handler.py` (flipped/escalated/eroded + trustworthy), `apps/counterevidence_plan/handler.py` (bias_flag + challenge queries) |
| 3 | **Stop/go signal (C-side).** `claim_drift` `trustworthy` and `counterevidence_plan` `bias_flag` are two of the six "what next" outputs of row 6; `fetch`/`sufficiency`/`saturation` (SPLIT B) emit the others. Kept adjacent here so bias/stability feed one challenge decision. | claim_drift, counterevidence_plan | manifested as `trustworthy` / `bias_flag` + refresh/challenge actions across the two manifests |
| 4 | **All 4 modes emit incomparable verdicts** (`trustworthy`, `bias_flag`, `conflicts`, `confirmed/refuted/indeterminate`) on different scales. No single "is this claim set sound / which numbers are wrong" answer exists, so the agent re-combines by eye. | all 4 apps | all 4 `apps/<id>/manifest.py` outputs |

## 2. Survivor design — one app: `claim_audit` (SPLIT C)

One tab-state, offline, read-only app. The `mode` param selects the audit;
every mode keeps its current input/output contract (params/outputs below are
the union of the existing manifests, namespaced per mode where they clash,
consolidated to ≤14 params). Extension-only: imports
`core.app.app_manager.AppHandler` + `apps/_lib.*` only; stdlib
`json/re/collections`; no execution, no writes, no network. One bounded
prior-claim snapshot persists in this app's own tab (`op=list|clear`) so
`drift` can compare across turns; other modes read explicit JSON.

### 2.1 Enriched manifest sketch

```python
MANIFEST = {
    "app_id": "claim_audit",
    "name": "Claim Audit",
    "description": (
        "Offline audit of a claim set across turns: one mode param selects "
        "drift (stability + trustworthy), challenge (confirmation-bias flag "
        "+ disconfirmation queries), reconcile (per-metric current value "
        "within tolerance) or recompute (statistics from rows vs claimed "
        "values). One tolerance-compare core, one claim-state fold. Stdlib, "
        "tab-state, no I/O."
    ),
    "parameters": [
        {"name": "mode", "type": "string", "required": True, "enum": [
            "drift", "challenge", "reconcile", "recompute"]},
        {"name": "op", "type": "string", "default": "run",
         "enum": ["run", "list", "clear"]},
        {"name": "state_json", "type": "string", "default": ""},
        {"name": "claim", "type": "string", "default": ""},
        {"name": "claims_json", "type": "string", "default": "[]"},
        {"name": "prior_json", "type": "string", "default": ""},
        {"name": "observations_json", "type": "string", "default": "[]"},
        {"name": "rows_json", "type": "string", "default": "[]"},
        {"name": "tolerance", "type": "number", "default": 0.0},
        {"name": "cmp", "type": "string", "default": "eq",
         "enum": ["eq", "gte", "lte"]},
        {"name": "max_rows", "type": "integer", "default": 20},
        {"name": "opts_json", "type": "string", "default": "{}"},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "required": True},
        {"name": "mode", "type": "string"},
        {"name": "rows", "type": "list"},
        {"name": "counts", "type": "object"},
        {"name": "trustworthy", "type": "boolean"},
        {"name": "bias_flag", "type": "boolean"},
        {"name": "conflicts", "type": "list"},
        {"name": "challenge_queries", "type": "list"},
        {"name": "verdict", "type": "string"},
        {"name": "next_action", "type": "string"},
        {"name": "handoff", "type": "string"},
        {"name": "audit_state", "type": "string"},
        {"name": "truncated", "type": "boolean"},
        {"name": "error", "type": "string"},
    ],
}
```

Budget accounting (binding, mirrors `scripts/bloat_check.py`):
modes = `len(mode.enum)` = **4 ≤ 8**; params = **12 ≤ 14** (max enum length
here is 4, so mode count is 4); handler target **< 900 LOC** (one
tolerance-compare core + one claim-state drift classifier + one bias/challenge
table — no per-mode re-implemented walkers); interface ≤ **50 lines per mode**
via `apps/_lib/interface` (`_INTERFACE_MAX_LINES=50`, one compact line per
output); no third-party imports (stdlib + `requirements.txt` only); deletions
**4 ≥ 2**, catalog net **4 deleted − 1 created = 3 ≥ 1**.

`opts_json` consolidates the original per-mode knobs unchanged: drift
escalation/erosion thresholds, challenge query templates and bias rules,
metric grouping keys and recompute statistic selectors.

### 2.2 Shared internals (one copy each)

- **Tolerance-compare core** (`reconcile` + `recompute`): one `abs(a−b) <=
  tolerance` comparator with `cmp=eq|gte|lte`; `reconcile` applies it to given
  per-metric observations, `recompute` to statistics derived from `rows_json`.
  One confirmed/refuted/indeterminate scale, no two incomparable verdicts.
- **Claim-state fold** (`drift` + `challenge`): one normalized claim identity
  (token overlap + stance) feeds `drift` (flipped/escalated/eroded vs
  `prior_json`) and `challenge` (confirmation-bias flag + disconfirmation
  queries). `trustworthy=false` or `bias_flag=true` both surface as a
  `next_action` to re-open the claim set in `research_loop` (SPLIT B).

### 2.3 Per-mode user-visible capability (why not just a handoff sketch)

| Mode (folds) | Thing the agent could NOT do before |
|---|---|
| `drift` (claim_drift) | Get cross-turn claim stability (flipped/escalated/eroded) + `trustworthy` — a claim that quietly changed meaning is flagged instead of silently trusted |
| `challenge` (counterevidence_plan) | Get disconfirmation queries + a confirmation-bias flag — the agent actively tries to break its own conclusion before committing |
| `reconcile` (metric_reconcile) | Get per-metric current values with agreeing/dissenting observations under tolerance — conflicting numbers on one metric are surfaced |
| `recompute` (metric_recompute) | Get statistics recomputed from raw rows compared to claimed values (confirmed/refuted/indeterminate) — a claimed number is verified, not taken on faith |

## 3. Deletion list

Delete these 4 app dirs on implementation (handler + manifest each):
`apps/claim_drift/`, `apps/counterevidence_plan/`, `apps/metric_reconcile/`,
`apps/metric_recompute/`.
Single survivor: `apps/claim_audit/` (`manifest.py` + `handler.py` per §2).

## 4. Migration notes

- SPLIT of the superseded 17-mode `proposals/merge/evidence_synth.md`
  (original sketch exceeded bloat budgets). Sibling halves: SPLIT A
  `proposals/merge/evidence_synth.md` (`extract|locate|verify|notebook|
  matrix|cluster|verdict|cite`) and SPLIT B `proposals/merge/research_loop.md`
  (`intake|plan|fetch|sufficiency|saturation`); do not re-add those as modes
  here.
- No queued proposals belong to this split (the 4 pending net-queue
  proposals fold into cluster A `source_hygiene`); section 4 records no
  supersessions here.
- Cross-survivor handoffs (re-point at implementation time): `drift` /
  `challenge` consume `verdict` / `matrix` rows from SPLIT A (row 6); their
  `next_action` re-opens `research_loop` `fetch` / `plan` (SPLIT B). No
  classifier is duplicated across survivors.
- Existing handoffs that name deleted app_ids (`claim_drift` `trustworthy`
  + refresh actions, `counterevidence_plan` `bias_flag` + challenge queries,
  `metric_reconcile` `conflicts`, `metric_recompute`
  `confirmed/refuted/indeterminate`) must be re-pointed at `claim_audit`
  mode params at implementation time.
- No `_lib` changes in this SPEC; if the implementer finds a shared
  tolerance-compare or claim-state helper worth lifting, file
  `proposals/_lib-requests.md` (gate owns `_lib`).

## 5. Simulator checks (run at implementation time, agent.md binding)

Observe, don't assert — one smoke per bullet via `tests/sim_observe.py`
semantics (open → execute → READ full context):
1. Manifest parses (`check_manifest` clean); interface renders ≤50 lines.
2. One smoke per mode (4): `drift` on a claim that flips vs `prior_json`
   (`trustworthy=false`); `challenge` on a claim set (bias flag + challenge
   queries); `reconcile` on per-metric observations with one outlier
   (`conflicts`); `recompute` on raw rows vs a claimed statistic
   (`confirmed/refuted/indeterminate`). Observe `success`, capped rows.
3. Tolerance proof: the same metric pair through `reconcile` and `recompute`
   yields the same confirmed/refuted verdict from one tolerance-compare core.
4. Trust/challenge proof: a flipped claim sets `trustworthy=false` and a
   confirmation-heavy set sets `bias_flag=true`; both emit a `next_action`
   that re-opens `research_loop` (no contradictory stop signal).
5. Caps proof: oversized input sets `truncated=True`, no exception; malformed
   JSON → clean `success=False`, prior-claim snapshot unchanged.
6. Sim/runner parity: same action dict through simulator `_dispatch` and
   production `AgentRunner` funnels through `AppTabManager.process_tab_operations`;
   own-tab `audit_state` echo readable in `generate_interface` (≤50 lines).
