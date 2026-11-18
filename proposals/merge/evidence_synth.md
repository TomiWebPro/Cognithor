# MERGE SPEC: `evidence_synth` cluster (B)

Status: draft for gate/ideate review. No code edits, no new apps — SPEC only.
Scope: fold 17 built apps into ONE survivor app `evidence_synth` with a `mode`
param. No queued (unbuilt) proposals belong to this cluster — the 4 pending
net-queue proposals (`contradiction_map`, `source_load_map`,
`comparison_matrix`, `research_strategy`) are folded into cluster A per the
cluster plan, so section 4 records no supersessions.

## 1. Overlap table (with file refs)

| # | Overlap | Apps involved | File refs |
|---|---|---|---|
| 1 | **Duplicate doc-cache.** Bounded `{doc_id: {text(, url)}}` dict, module-global fallback map, explicit state-seed param, `_update_tabs` echo, same caps (`max_docs` 10/30). `evidence_passage` locates passages, `grounding_check` verifies quotes — same cache, complementary ops. | `evidence_passage` vs `grounding_check` | `apps/evidence_passage/handler.py:25-26` (caps), `:63-64` (`_DOCS` fallback + `doc_state` authoritative), `:105` (`def _parse_docs`), `:186` (`def _score_passage`), `:190-217` (token_overlap+phrase+number+cue scoring) · `apps/grounding_check/handler.py:25-26` (caps), `:42-43` (`_DOCS` fallback + `docs_state`), `:127` (`def _fold_chars`), `:188` (`def _match`), `:209-225` (token sliding-window) |
| 2 | **URL canonicalize/dedupe copies #4–5.** Same tracking-param strip + canonicalizer as cluster A row 1. | `citation_builder`, `source_notebook`, `fetch_queue` | `apps/citation_builder/handler.py:45` (`_DEFAULT_STRIP`), `:144` (`def _canonical_url`), `:180` (`def _dedupe_key`) · `apps/source_notebook/handler.py:15` (`_TRACKING_PARAMS`), `:83` (`def _normalize_sources`) · `apps/fetch_queue/handler.py:61` (`_TRACKING_PARAMS`), `:144` (`def _canonical_url`) — all five copies collapse into the survivor's one shared helper (same helper as cluster A survivor; filed via `proposals/_lib-requests.md` if gate splits helpers) |
| 3 | **Stance vocabulary + aggregation ×2.** Both define `_STANCES = {supports, contradicts, neutral}`; `evidence_matrix` counts supports/contradicts per claim to fire `conflicts`, `claim_verdict` aggregates the same stances into supported/refuted/uncertain. One stance fold, two report shapes. | `evidence_matrix` vs `claim_verdict` | `apps/evidence_matrix/handler.py:10` (`_STANCES`), `:94-99` (per-claim support/contradict counting → conflicts) · `apps/claim_verdict/handler.py:11` (`_STANCES`) |
| 4 | **Claim clustering vs claim ledger.** `claim_cluster` groups near-duplicates (token overlap) and counts distinct sources; `source_notebook` ledgers sources+claims+quotes; `evidence_matrix` ledgers question×evidence. Three registries of the same claim objects with different keys. | `claim_cluster` vs `source_notebook` vs `evidence_matrix` | `apps/claim_cluster/handler.py:163` (`def _tokens`), `:181` (`def _cluster_claims`) · `apps/source_notebook/handler.py:145` (ledger normalize) · `apps/evidence_matrix/handler.py:48` (`def _normalize_evidence`) |
| 5 | **Numeric-evidence split.** `metric_reconcile` groups observations by metric and picks current value within tolerance; `metric_recompute` recomputes statistics from rows and compares under tolerance. Same tolerance-compare core, different input (given values vs raw rows). | `metric_reconcile` vs `metric_recompute` | `apps/metric_reconcile/handler.py` (`tolerance`, per-metric rows, `conflicts`) · `apps/metric_recompute/handler.py` (`tolerance` + eq/gte/lte, confirmed/refuted/indeterminate) |
| 6 | **Stop/go signals scattered.** `evidence_sufficiency` (sufficient + weakest), `evidence_saturation` (saturated + trend), `fetch_queue` (exhausted + coverage), `query_planner` (next_query), `claim_drift` (trustworthy + refresh actions), `counterevidence_plan` (bias_flag + challenge queries). Six "what next" outputs — the loop-control primitive is smeared across six apps. | `evidence_sufficiency` + `evidence_saturation` + `fetch_queue` + `query_planner` + `claim_drift` + `counterevidence_plan` | manifested as `sufficient` / `saturated` / `exhausted` / `next_query+next_params` / `trustworthy` / `bias_flag` outputs across the six manifests |
| 7 | **Front-gate → plan → cite chain re-pastes params.** `question_intake` emits `query_params`+`outline_params`; `query_planner` emits `next_params`; `citation_builder` emits `draft_hint`/`review_hint`; `answer_seed` (cluster C) consumes verdict rows. Long param-paste chains that one registry could serve directly. | `question_intake` + `query_planner` + `citation_builder` | `apps/question_intake/handler.py` (`query_params`, `outline_params` outputs) · `apps/answer_seed/handler.py:292-295` (`seed_params`/`review_params`) · `apps/answer_outline/handler.py:288` (`draft_params`) |

## 2. Survivor design: `evidence_synth` (ONE app, `mode` param)

Control primitive (why this survivor is not just an offline template): it owns
**loop control** — the single authority answering "what next?". The
`sufficiency` (stop/go), `saturation` (stop/pivot), `fetch` (budget/exhausted)
and `plan` (next-query) modes share one registry, so the stop verdict, the
fetch budget and the next query can never disagree (today all three are derived
independently per turn). The survivor's `next_action` output is the only
loop-advance signal the research loop needs.

Enriched manifest sketch:

```python
MANIFEST = {
    "app_id": "evidence_synth",
    "name": "Evidence Synth",
    "description": (
        "Single evidence registry + loop-control gate for the research loop: "
        "ledger, mine, locate, verify, weigh, reconcile and cite evidence, "
        "and emit the authoritative stop/go/next signal. Offline, stdlib, no I/O."
    ),
    "parameters": [
        {"name": "mode", "type": "string", "required": True,
         "enum": ["intake", "plan", "fetch", "notebook", "extract",
                  "locate", "verify", "matrix", "cluster", "verdict",
                  "drift", "reconcile", "recompute", "challenge",
                  "sufficiency", "saturation", "cite"],
         "description": "Which synthesis pass to run (one per call)."},
        {"name": "max_rows", "type": "integer", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "required": False, "default": 240},
        # per-mode inputs (only the selected mode's inputs are read)
        {"name": "question", ...},       # intake
        {"name": "goal", ...},           # plan
        {"name": "candidates_json", ...},# fetch
        {"name": "sources_json", ...},   # notebook | cite
        {"name": "text", ...},           # extract
        {"name": "claim", ...},          # locate | verdict | challenge
        {"name": "docs_json", ...},      # locate | verify
        {"name": "quotes", ...},         # verify
        {"name": "claims_json", ...},    # matrix | cluster | sufficiency | saturation
        {"name": "observations_json", ...}, # reconcile
        {"name": "rows_json", ...},      # recompute
    ],
    "outputs": [
        {"name": "success", ...}, {"name": "mode", ...},
        {"name": "rows", ...},            # mode-specific capped rows
        {"name": "next_action", ...},     # THE control output: stop/go/next signal
        {"name": "ready", ...},           # verdict/cite readiness flags
        {"name": "handoff", ...},         # ready-to-paste next-app params
        {"name": "truncated", ...}, {"name": "error", ...},
    ],
}
```

Every mode and the user-visible capability it adds:

| Mode | Folded from | User-visible capability added |
|---|---|---|
| `intake` | `question_intake` | Scoped question: ambiguities + clarifying questions + refined goal |
| `plan` | `query_planner` | Sub-query ledger + next query as ready-to-run params |
| `fetch` | `fetch_queue` | Budgeted ordered fetch batch + skip reasons + exhausted flag |
| `notebook` | `source_notebook` | Evidence ledger (sources+claims+quotes) + citation-ready draft |
| `extract` | `claim_extract` | Ranked candidate claims/quotes mined from text |
| `locate` | `evidence_passage` | Quotable passages per claim + stance hints |
| `verify` | `grounding_check` | Quote-fidelity verdict + all_grounded gate |
| `matrix` | `evidence_matrix` | Question×evidence stance view + conflicts + gaps + readiness |
| `cluster` | `claim_cluster` | Near-duplicate claim groups + corroborated/contested verdicts |
| `verdict` | `claim_verdict` | Per-claim supported/refuted/uncertain + confidence + citations |
| `drift` | `claim_drift` | Cross-turn stability (flipped/escalated/eroded) + trustworthy signal |
| `reconcile` | `metric_reconcile` | Per-metric current value + agreeing/dissenting split |
| `recompute` | `metric_recompute` | Recomputed statistics vs claimed values (confirmed/refuted/indeterminate) |
| `challenge` | `counterevidence_plan` | Disconfirmation queries + confirmation-bias flag |
| `sufficiency` | `evidence_sufficiency` | Stop/go gate: sufficient flag + weakest sub-question + next action |
| `saturation` | `evidence_saturation` | Diminishing-returns verdict: saturated flag + stop/pivot handoff |
| `cite` | `citation_builder` | Numbered references + claim→[n] map + refs block, uncited/unused flagged |

Shared internals (one copy): doc-cache (`locate`+`verify`), `_STANCES` fold
(`matrix`+`verdict`), token-overlap core (`extract`+`cluster`), tolerance-compare
core (`reconcile`+`recompute`), canonical-URL helper (row 2), one tab-state
registry shape with per-mode views.

## 3. Deletion list (after survivor lands + sim smoke passes)

Delete these 17 app dirs entirely:

- `apps/evidence_matrix/`, `apps/claim_extract/`, `apps/claim_verdict/`
- `apps/claim_cluster/`, `apps/claim_drift/`, `apps/grounding_check/`
- `apps/evidence_passage/`, `apps/evidence_sufficiency/`, `apps/evidence_saturation/`
- `apps/citation_builder/`, `apps/source_notebook/`
- `apps/metric_reconcile/`, `apps/metric_recompute/`, `apps/counterevidence_plan/`
- `apps/query_planner/`, `apps/question_intake/`, `apps/fetch_queue/`

## 4. Queued proposals to mark SUPERSEDED

None. No gate-accepted-but-unbuilt proposal belongs to this cluster (the four
pending net-queue proposals fold into cluster A). If a future queued proposal
targets claim/evidence synthesis, fold it as a new `mode` here instead of a new
app.

## 5. Simulator checks (for implementation time, per agent.md binding)

Run via `tests/sim_observe.py` semantics — observe, don't assert; one smoke per
mode (17 smokes, max 2 modes per run per COORDINATION.md rule 1, ~9 runs):

1. Manifest parses, registry picks up `evidence_synth`, no core edits.
2. Per mode: open tab → execute with minimal representative input → READ full context → close. Observe: `success`, capped rows, `handoff`/`next_action` present where the old app emitted ready-to-paste params.
3. Loop-control coherence: run `plan` → `fetch` → `sufficiency` → `saturation` on one shared registry and observe the four `next_action` signals agree (no stop-while-unfetched, no fetch-while-saturated contradiction).
4. Observe doc-cache sharing: `locate` then `verify` against the same cached doc without re-pasting text (single cache, two ops — the row-1 fix).
5. Observe stance coherence: `matrix` conflicts and `verdict` verdicts computed from one `_STANCES` fold over the same evidence set.
6. Observe caps path (`max_rows=1`, tiny `max_chars`) → `truncated=True`, no exception; malformed JSON → clean `success=False`, state unchanged.
7. Sim/runner parity: same action dict through simulator `_dispatch` and `AgentRunner` funnels through `AppTabManager.process_tab_operations`; own-tab state echo readable in `generate_interface` (≤50 lines).
