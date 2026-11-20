# MERGE SPEC — `evidence_synth` cluster, SPLIT B (`research_loop` survivor)

Status: IMPLEMENTED — survivor `apps/research_loop/` built (5 modes
intake/plan/fetch/sufficiency/saturation over one bounded loop registry and one
next_action classifier emitting stop/pivot/fetch; folded `apps/question_intake/`,
`apps/query_planner/`, `apps/fetch_queue/`, `apps/evidence_sufficiency/` and
`apps/evidence_saturation/` deleted). Bloat gate PASS (modes 5<=8, params 12<=14,
handler 854<=900 LOC, interface 9-15 lines/mode <=50, stdlib+requirements only,
deleted 5>=2, net 5 deleted - 1 created = 4>=1 decrease); simulator smoke per
mode observed in `tests/sim_observe.py` (intake ambiguities + refined goal, plan
sub-query ledger + fetch-ready next_params, plan->fetch paste with no hand-written
JSON, fetch canonicalize/dedupe/skip + exhausted, sufficiency score + weakest,
saturation trend + pivot, caps truncated, malformed JSON / unknown mode clean
errors, stop and pivot terminal signals from one classifier). No new app dirs;
P2/waste issues untouched.
SPLIT B of the original 17-mode `evidence_synth` cluster SPEC (split
2026-11-19: the original sketch exceeded bloat budgets — 17 modes > 8,
14 params at the cap, handler > 900 LOC estimated). This slice owns the
**loop control** primitive: the single authority answering "what next?" —
stop/go, fetch budget and next query share one registry so they can never
disagree (today all four signals are derived independently per turn). The
evidence-synthesis half is SPLIT A: `proposals/merge/evidence_synth.md`
(survivor `apps/evidence_synth/`, modes
`extract|locate|verify|notebook|matrix|cluster|verdict|cite`); the claim
stability/bias/numeric half is SPLIT C: `proposals/merge/claim_audit.md`
(survivor `apps/claim_audit/`, modes
`drift|challenge|reconcile|recompute`). Do NOT implement this file together
with SPLIT A or SPLIT C — each split is an independent SPEC with its own
survivor, deletion list and commit.

Scope: 5 live apps folded as modes of ONE survivor `apps/research_loop/`.

## 1. Overlap table

All refs are `apps/<id>/manifest.py` + `apps/<id>/handler.py` (header
docstrings confirm behavior; overlap rows from the superseded 17-mode SPEC,
row 6 + the upstream half of rows 2/7).

| # | Overlap | Apps involved | File refs |
|---|---------|---------------|-----------|
| 1 | **Stop/go signals scattered.** `evidence_sufficiency` (sufficient + weakest), `evidence_saturation` (saturated + trend), `fetch_queue` (exhausted + coverage), `query_planner` (next_query) — four "what next" outputs smeared across four apps, each computed independently so they can contradict each other. One `next_action` from one registry. | evidence_sufficiency, evidence_saturation, fetch_queue, query_planner | manifested as `sufficient` / `saturated` / `exhausted` / `next_query+next_params` across the four manifests |
| 2 | **Front-gate → plan re-pastes params.** `question_intake` emits `query_params`+`outline_params`; `query_planner` emits `next_params`. Long param-paste chain one registry can serve directly. | question_intake, query_planner | `apps/question_intake/handler.py` (`query_params`, `outline_params` outputs), `apps/query_planner/handler.py` (`next_params`) |
| 3 | **URL canonicalize/dedupe (B-side).** `fetch_queue` holds the third copy of the tracking-param strip + canonicalizer (`citation_builder` / `source_notebook` are SPLIT A). Collapses into one helper at implementation time (filed via `proposals/_lib-requests.md` if gate splits helpers). | fetch_queue | `apps/fetch_queue/handler.py:61` (`_TRACKING_PARAMS`), `:144` (`def _canonical_url`) |
| 4 | **All 5 modes emit incomparable control signals** (`sufficient`, `saturated`, `exhausted`, `next_query`, `refined_goal`) on different shapes. No single "stop / pivot / fetch next" answer exists, so the agent opens 3–4 tabs and reconciles by eye. | all 5 apps | all 5 `apps/<id>/manifest.py` outputs |

## 2. Survivor design — one app: `research_loop` (SPLIT B)

One tab-state, offline, read-only app. The `mode` param selects the control
step; every mode keeps its current input/output contract (params/outputs below
are the union of the existing manifests, namespaced per mode where they clash,
consolidated to ≤14 params). Extension-only: imports
`core.app.app_manager.AppHandler` + `apps/_lib.*` only; stdlib
`json/re/collections`; no execution, no writes, no network. One bounded
loop registry persists in this app's own tab (`op=list|clear`) so
`intake → plan → fetch → sufficiency → saturation` all read the same state.

### 2.1 Enriched manifest sketch

```python
MANIFEST = {
    "app_id": "research_loop",
    "name": "Research Loop",
    "description": (
        "Single loop-control authority for the research loop: one mode param "
        "selects intake/plan/fetch/sufficiency/saturation passes over a shared "
        "sub-query + evidence registry, emitting one coherent next_action — "
        "stop, pivot or the next bounded fetch batch — so the stop verdict, "
        "the fetch budget and the next query can never disagree. Stdlib, "
        "tab-state, no I/O."
    ),
    "parameters": [
        {"name": "mode", "type": "string", "required": True, "enum": [
            "intake", "plan", "fetch", "sufficiency", "saturation"]},
        {"name": "op", "type": "string", "default": "run",
         "enum": ["run", "list", "clear"]},
        {"name": "state_json", "type": "string", "default": ""},
        {"name": "question", "type": "string", "default": ""},
        {"name": "goal", "type": "string", "default": ""},
        {"name": "candidates_json", "type": "string", "default": "[]"},
        {"name": "claims_json", "type": "string", "default": "[]"},
        {"name": "subquestions_json", "type": "string", "default": "[]"},
        {"name": "max_queries", "type": "integer", "default": 10},
        {"name": "max_fetch", "type": "integer", "default": 10},
        {"name": "max_rows", "type": "integer", "default": 20},
        {"name": "opts_json", "type": "string", "default": "{}"},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "required": True},
        {"name": "mode", "type": "string"},
        {"name": "rows", "type": "list"},
        {"name": "counts", "type": "object"},
        {"name": "next_action", "type": "string"},
        {"name": "next_params", "type": "string"},
        {"name": "sufficient", "type": "boolean"},
        {"name": "saturated", "type": "boolean"},
        {"name": "exhausted", "type": "boolean"},
        {"name": "weakest", "type": "string"},
        {"name": "handoff", "type": "string"},
        {"name": "loop_state", "type": "string"},
        {"name": "truncated", "type": "boolean"},
        {"name": "error", "type": "string"},
    ],
}
```

Budget accounting (binding, mirrors `scripts/bloat_check.py`):
modes = `len(mode.enum)` = **5 ≤ 8**; params = **12 ≤ 14**; handler target
**< 900 LOC** (one sub-query ledger + one coverage/exhaustion evaluator + one
sufficiency/saturation classifier — no per-mode re-implemented walkers);
interface ≤ **50 lines per mode** via `apps/_lib/interface`
(`_INTERFACE_MAX_LINES=50`, one compact line per output); no third-party
imports (stdlib + `requirements.txt` only); deletions **5 ≥ 2**, catalog net
**5 deleted − 1 created = 4 ≥ 1**.

`opts_json` consolidates the original per-mode knobs unchanged: ambiguity
tags, query-budget weights, coverage floor, saturation window/trend threshold
and the canonical-URL tracking-param set (row 3).

### 2.2 The single `next_action` (control primitive)

One classifier maps the shared registry to exactly one terminal signal:
`stop` (sufficiency met), `pivot` (saturated / insufficient-but-exhausted),
or `fetch` with a ready-to-run `next_params` batch. `sufficient`,
`saturated` and `exhausted` are all derived from the same registry, so the
three can never disagree (today they are independent per turn). `handoff`
carries `next_params` forward with no re-paste (row 2).

### 2.3 Per-mode user-visible capability (why not just a handoff sketch)

| Mode (folds) | Thing the agent could NOT do before |
|---|---|
| `intake` (question_intake) | Get a scoped question with ambiguities, clarifying questions and a refined goal — research starts with a well-posed question, not the raw ask |
| `plan` (query_planner) | Get a sub-query ledger + the next query as ready-to-run params — the agent follows a plan instead of re-guessing queries each turn |
| `fetch` (fetch_queue) | Get a budgeted, ordered fetch batch with skip reasons and `exhausted` — one canonical URL is fetched once, within budget |
| `sufficiency` (evidence_sufficiency) | Get a stop/go gate with the weakest sub-question named — the agent knows when to stop and what is still missing |
| `saturation` (evidence_saturation) | Get a diminishing-returns verdict with a stop/pivot handoff — the agent stops querying when more queries stop helping |

## 3. Deletion list

Delete these 5 app dirs on implementation (handler + manifest each):
`apps/question_intake/`, `apps/query_planner/`, `apps/fetch_queue/`,
`apps/evidence_sufficiency/`, `apps/evidence_saturation/`.
Single survivor: `apps/research_loop/` (`manifest.py` + `handler.py` per §2).

## 4. Migration notes

- SPLIT of the superseded 17-mode `proposals/merge/evidence_synth.md`
  (original sketch exceeded bloat budgets). Sibling halves: SPLIT A
  `proposals/merge/evidence_synth.md` (`extract|locate|verify|notebook|
  matrix|cluster|verdict|cite`) and SPLIT C `proposals/merge/claim_audit.md`
  (`drift|challenge|reconcile|recompute`); do not re-add those as modes here.
- No queued proposals belong to this split (the 4 pending net-queue
  proposals fold into cluster A `source_hygiene`); section 4 records no
  supersessions here.
- Cross-survivor handoffs (re-point at implementation time): `sufficiency` /
  `saturation` consume `extract` / `verify` ready claims (SPLIT A, row 6);
  `fetch` shares the canonical-URL helper with `notebook` / `cite` (SPLIT A,
  row 2); `plan` `next_params` and `question_intake` `outline_params` feed the
  answer chain. No classifier is duplicated across survivors.
- Existing handoffs that name deleted app_ids (`query_planner` `next_params`,
  `fetch_queue` `exhausted`/`coverage`, `evidence_sufficiency` `weakest`,
  `evidence_saturation` `trend`) must be re-pointed at `research_loop` mode
  params at implementation time.
- No `_lib` changes in this SPEC; if the implementer finds a shared
  canonical-URL helper worth lifting, file `proposals/_lib-requests.md`
  (gate owns `_lib`).

## 5. Simulator checks (run at implementation time, agent.md binding)

Observe, don't assert — one smoke per bullet via `tests/sim_observe.py`
semantics (open → execute → READ full context):
1. Manifest parses (`check_manifest` clean); interface renders ≤50 lines.
2. One smoke per mode (5): `intake` on a vague question (ambiguities + goal);
   `plan` on a goal (sub-query ledger + `next_params`); `fetch` on candidate
   URLs (ordered batch + skip reasons + `exhausted`); `sufficiency` on
   claims+subquestions (gate + `weakest`); `saturation` on claims+trend
   (flag + stop/pivot handoff). Observe `success`, capped rows, `next_action`.
3. Loop-control coherence proof: `intake → plan → fetch → sufficiency →
   saturation` on one shared `state_json`; observe the four `next_action`
   signals agree — no stop-while-unfetched, no fetch-while-saturated.
4. Handoff proof: `plan` `next_params` pastes straight into `fetch`
   `candidates_json` with no hand-written JSON (row 2).
5. Caps proof: `max_fetch`/`max_rows` small → `truncated=True`, no exception;
   malformed JSON → clean `success=False`, loop registry unchanged.
6. Sim/runner parity: same action dict through simulator `_dispatch` and
   production `AgentRunner` funnels through `AppTabManager.process_tab_operations`;
   own-tab `loop_state` echo readable in `generate_interface` (≤50 lines).
