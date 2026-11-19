# MERGE SPEC — `evidence_synth` cluster, SPLIT A (`evidence_synth` survivor)

Status: IMPLEMENTED — survivor `apps/evidence_synth/` built (8 modes
extract/locate/verify/notebook/matrix/cluster/verdict/cite over four shared
internals: one doc-cache, one stance fold, one token-overlap core, one
canonical-URL helper); folded `claim_extract` / `evidence_passage` /
`grounding_check` / `source_notebook` / `evidence_matrix` / `claim_cluster` /
`claim_verdict` / `citation_builder` deleted. Bloat gate PASS (900 LOC, 13
params, net -7); simulator smoke PASS per mode.
SPLIT A of the original 17-mode `evidence_synth` cluster SPEC (split
2026-11-19: the original sketch exceeded bloat budgets — 17 modes > 8,
14 params at the cap, handler > 900 LOC estimated across 17 per-mode
walkers). Do NOT implement the original 17-mode sketch. The cluster is now
three independent, within-budget SPECs:

- SPLIT A: this file (`evidence_synth`, 8 modes) — the evidence registry +
  synthesis + citation core.
- SPLIT B: `proposals/merge/research_loop.md` (survivor `apps/research_loop/`,
  5 modes `intake|plan|fetch|sufficiency|saturation`) — the "what next" loop
  control.
- SPLIT C: `proposals/merge/claim_audit.md` (survivor `apps/claim_audit/`,
  4 modes `drift|challenge|reconcile|recompute`) — claim stability, bias and
  numeric reconciliation.

Do NOT implement these three files together — each split is an independent
SPEC with its own survivor, deletion list and commit. No queued (unbuilt)
proposals belong to this cluster — the 4 pending net-queue proposals
(`contradiction_map`, `source_load_map`, `comparison_matrix`,
`research_strategy`) fold into cluster A (`source_hygiene`) per the cluster
plan, so section 4 records no supersessions.

Scope: 8 live apps folded as modes of ONE survivor `apps/evidence_synth/`.

## 1. Overlap table

All refs are `apps/<id>/manifest.py` + `apps/<id>/handler.py` (header
docstrings confirm behavior; overlap rows from the superseded 17-mode SPEC,
rows 1/2/3/4 + the citation tail of row 7). Rows 5/6 are split across
survivors — see §4 migration notes.

| # | Overlap | Apps involved | File refs |
|---|---------|---------------|-----------|
| 1 | **Duplicate doc-cache.** Bounded `{doc_id: {text(, url)}}` dict, module-global fallback map, explicit state-seed param, `_update_tabs` echo, same caps (`max_docs` 10/30). `evidence_passage` locates passages, `grounding_check` verifies quotes — same cache, complementary ops. | evidence_passage, grounding_check | `apps/evidence_passage/handler.py:25-26` (caps), `:63-64` (`_DOCS` fallback + `doc_state` authoritative), `:105` (`def _parse_docs`), `:186` (`def _score_passage`) · `apps/grounding_check/handler.py:25-26` (caps), `:42-43` (`_DOCS` fallback + `docs_state`), `:127` (`def _fold_chars`), `:188` (`def _match`) |
| 2 | **URL canonicalize/dedupe (A-side).** Same tracking-param strip + canonicalizer as `source_notebook`; `fetch_queue` (SPLIT B) is the third copy. These two copies collapse into the survivor's one shared helper (filed via `proposals/_lib-requests.md` if gate splits helpers). | citation_builder, source_notebook | `apps/citation_builder/handler.py:45` (`_DEFAULT_STRIP`), `:144` (`def _canonical_url`), `:180` (`def _dedupe_key`) · `apps/source_notebook/handler.py:15` (`_TRACKING_PARAMS`), `:83` (`def _normalize_sources`) |
| 3 | **Stance vocabulary + aggregation ×2.** Both define `_STANCES = {supports, contradicts, neutral}`; `evidence_matrix` counts supports/contradicts per claim to fire `conflicts`, `claim_verdict` aggregates the same stances into supported/refuted/uncertain. One stance fold, two report shapes. | evidence_matrix, claim_verdict | `apps/evidence_matrix/handler.py:10` (`_STANCES`), `:94-99` (per-claim counting → conflicts) · `apps/claim_verdict/handler.py:11` (`_STANCES`) |
| 4 | **Claim clustering vs claim ledger.** `claim_cluster` groups near-duplicates (token overlap) and counts distinct sources; `source_notebook` ledgers sources+claims+quotes; `evidence_matrix` ledgers question×evidence. Three registries of the same claim objects with different keys. | claim_cluster, source_notebook, evidence_matrix | `apps/claim_cluster/handler.py:163` (`def _tokens`), `:181` (`def _cluster_claims`) · `apps/source_notebook/handler.py:145` (ledger normalize) · `apps/evidence_matrix/handler.py:48` (`def _normalize_evidence`) |
| 5 | **Claim-mining token overlap.** `claim_extract` ranks candidate claims/quotes by token overlap; `claim_cluster` groups near-duplicate claims by the same token overlap. One token-overlap core, two report shapes. | claim_extract, claim_cluster | `apps/claim_extract/handler.py` (token scoring), `apps/claim_cluster/handler.py:163,181` |
| 6 | **Front-gate → cite chain re-pastes params (A-side).** `citation_builder` emits `draft_hint`/`review_hint` and consumes verdict/claim rows; `source_notebook` emits a citation-ready draft. `question_intake` / `query_planner` (SPLIT B) are the upstream producers. One registry serves the cite step directly. | citation_builder, source_notebook | `apps/citation_builder/handler.py`, `apps/source_notebook/handler.py`, `apps/answer_seed/handler.py:292-295` |
| 7 | **All 8 modes emit incomparable verdicts** (`ready`, `grounded`, `all_grounded`, `trustworthy`, `confidence`) on different scales. No single "which claims are backed / cited" answer exists, so the agent re-combines by eye each turn. | all 8 apps | all 8 `apps/<id>/manifest.py` outputs |

## 2. Survivor design — one app: `evidence_synth` (SPLIT A)

One tab-state, offline, read-only app. The `mode` param selects the lens;
every mode keeps its current input/output contract (params/outputs below are
the union of the existing manifests, namespaced per mode where they clash,
consolidated to ≤14 params). Extension-only: imports
`core.app.app_manager.AppHandler` + `apps/_lib.*` only; stdlib
`json/re/collections`; no execution, no writes, no network. One bounded
doc-cache persists in this app's own tab (`op=list|clear`); all other modes
read explicit JSON state.

### 2.1 Enriched manifest sketch

```python
MANIFEST = {
    "app_id": "evidence_synth",
    "name": "Evidence Synth",
    "description": (
        "One evidence registry + synthesis core for the research loop: mine "
        "claims, locate and verify quotes against one shared doc-cache, build "
        "a source/claim notebook, view question x evidence stances, cluster "
        "near-duplicate claims, score per-claim verdicts and emit numbered "
        "citations. One stance fold and one token-overlap core. Stdlib, "
        "tab-state, no I/O."
    ),
    "parameters": [
        {"name": "mode", "type": "string", "required": True, "enum": [
            "extract", "locate", "verify", "notebook", "matrix", "cluster",
            "verdict", "cite"]},
        {"name": "op", "type": "string", "default": "run",
         "enum": ["run", "list", "clear"]},
        {"name": "docs_json", "type": "string", "default": ""},
        {"name": "quotes", "type": "string", "default": "[]"},
        {"name": "text", "type": "string", "default": ""},
        {"name": "claim", "type": "string", "default": ""},
        {"name": "claims_json", "type": "string", "default": "[]"},
        {"name": "sources_json", "type": "string", "default": "[]"},
        {"name": "question", "type": "string", "default": ""},
        {"name": "max_docs", "type": "integer", "default": 30},
        {"name": "max_rows", "type": "integer", "default": 20},
        {"name": "max_chars", "type": "integer", "default": 240},
        {"name": "opts_json", "type": "string", "default": "{}"},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "required": True},
        {"name": "mode", "type": "string"},
        {"name": "rows", "type": "list"},
        {"name": "counts", "type": "object"},
        {"name": "ready", "type": "boolean"},
        {"name": "all_grounded", "type": "boolean"},
        {"name": "conflicts", "type": "list"},
        {"name": "handoff", "type": "string"},
        {"name": "refs", "type": "string"},
        {"name": "doc_state", "type": "string"},
        {"name": "truncated", "type": "boolean"},
        {"name": "error", "type": "string"},
    ],
}
```

Budget accounting (binding, mirrors `scripts/bloat_check.py`):
modes = `len(mode.enum)` = **8 ≤ 8**; params = **13 ≤ 14**; handler target
**< 900 LOC** (one doc-cache, one stance fold, one token-overlap core, one
canonical-URL helper — no per-mode re-implemented walkers); interface ≤ **50
lines per mode** via `apps/_lib/interface` (`_INTERFACE_MAX_LINES=50`, one
compact line per output); no third-party imports (stdlib + `requirements.txt`
only); deletions **8 ≥ 2**, catalog net **8 deleted − 1 created = 7 ≥ 1**.

`opts_json` consolidates the original per-mode knobs unchanged: stance scale
(`supports|contradicts|neutral`), token-overlap threshold, canonical-URL
tracking-param set, number/cue scoring flags and citation numbering style.

### 2.2 Shared internals (one copy each)

- **Doc-cache** (`locate` + `verify`): bounded `{doc_id: {text(, url)}}` with
  module-global fallback + authoritative `docs_json`/`doc_state` seed; one
  `_parse_docs`, one passage matcher. `locate` then `verify` against the same
  cached doc without re-pasting text (the row-1 fix).
- **Stance fold** (`matrix` + `verdict`): one `_STANCES =
  {supports, contradicts, neutral}`; `matrix` reports per-claim counts +
  conflicts, `verdict` aggregates the same stances into supported/refuted/
  uncertain with confidence. No two incomparable verdicts.
- **Token-overlap core** (`extract` + `cluster`): one tokenizer/overlap scorer
  ranks candidate claims and groups near-duplicates.
- **Canonical-URL helper** (`notebook` + `cite`): one tracking-param strip +
  canonicalizer/dedupe key, shared with SPLIT B's `fetch` mode at
  implementation time (row 2).

### 2.3 Per-mode user-visible capability (why not just a handoff sketch)

| Mode (folds) | Thing the agent could NOT do before |
|---|---|
| `extract` (claim_extract) | Get ranked candidate claims/quotes mined from raw text — claims start as evidence, not as the agent's own paraphrase |
| `locate` (evidence_passage) | Get quotable passages per claim with stance hints from one cached doc — no re-pasting text each turn |
| `verify` (grounding_check) | Get a quote-fidelity verdict + `all_grounded` gate — ungrounded quotes block an answer instead of shipping silently |
| `notebook` (source_notebook) | Get one ledger of sources+claims+quotes with a citation-ready draft — three registries collapse to one |
| `matrix` (evidence_matrix) | Get a question×evidence stance view with conflicts and gaps — see where evidence contradicts itself |
| `cluster` (claim_cluster) | Get near-duplicate claim groups with corroborated/contested verdicts — the same claim is not counted twice from two sources |
| `verdict` (claim_verdict) | Get per-claim supported/refuted/uncertain + confidence + citations — one comparable verdict, not five synonyms |
| `cite` (citation_builder) | Get numbered references + claim→[n] map with uncited/unused flagged — every claim is traceable to a source |

## 3. Deletion list

Delete these 8 app dirs on implementation (handler + manifest each):
`apps/claim_extract/`, `apps/evidence_passage/`, `apps/grounding_check/`,
`apps/source_notebook/`, `apps/evidence_matrix/`, `apps/claim_cluster/`,
`apps/claim_verdict/`, `apps/citation_builder/`.
Single survivor: `apps/evidence_synth/` (`manifest.py` + `handler.py` per §2).

## 4. Migration notes

- SPLIT of the superseded 17-mode `proposals/merge/evidence_synth.md`
  (original sketch exceeded bloat budgets). Sibling halves: SPLIT B
  `proposals/merge/research_loop.md` (`intake|plan|fetch|sufficiency|
  saturation`) and SPLIT C `proposals/merge/claim_audit.md`
  (`drift|challenge|reconcile|recompute`); do not re-add those as modes here.
- No queued proposals belong to this split (the 4 pending net-queue
  proposals fold into cluster A `source_hygiene`); section 4 records no
  supersessions here.
- Cross-survivor handoffs (re-point at implementation time): `extract`/`verify`
  ready claims → `research_loop` `sufficiency`/`saturation` inputs (row 6);
  `verdict`/`matrix` rows → `claim_audit` `drift`/`challenge` inputs;
  `notebook`/`cite` canonical URL + citation drafts ↔ `research_loop` `fetch`
  budget (row 2/7). No classifier is duplicated across survivors.
- Existing handoffs that name deleted app_ids (`evidence_passage` /
  `grounding_check` `doc_state`, `citation_builder` `draft_hint`/`review_hint`,
  `source_notebook` `ledger_params`) must be re-pointed at `evidence_synth`
  mode params at implementation time.
- No `_lib` changes in this SPEC; if the implementer finds a shared doc-cache,
  stance-fold or canonical-URL helper worth lifting, file
  `proposals/_lib-requests.md` (gate owns `_lib`).

## 5. Simulator checks (run at implementation time, agent.md binding)

Observe, don't assert — one smoke per bullet via `tests/sim_observe.py`
semantics (open → execute → READ full context):
1. Manifest parses (`check_manifest` clean); interface renders ≤50 lines.
2. One smoke per mode (8): `extract` on a short claim-bearing text; `locate`
   on a seeded doc; `verify` on a quote against the cached doc; `notebook`
   on sources+claims+quotes; `matrix` on question×evidence rows;
   `cluster` on near-duplicate claims; `verdict` on stance rows; `cite` on
   numbered sources. Observe `success`, capped rows and `handoff`/`refs`.
3. Doc-cache proof: `locate` then `verify` against the same cached doc
   (no re-pasted text) — one cache, two ops (row-1 fix).
4. Stance/coherence proof: `matrix` conflicts and `verdict` verdicts computed
   from one `_STANCES` fold over the same `claims_json` — no contradiction.
5. Token-overlap proof: `extract` candidates and `cluster` groups share one
   overlap core on the same `text`.
6. Caps proof: `max_rows=1`, tiny `max_chars` → `truncated=True`, no
   exception; malformed JSON → clean `success=False`, doc-cache unchanged.
7. Sim/runner parity: same action dict through simulator `_dispatch` and
   production `AgentRunner` funnels through `AppTabManager.process_tab_operations`;
   own-tab `doc_state` echo readable in `generate_interface` (≤50 lines).
