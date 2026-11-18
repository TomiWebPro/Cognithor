# MERGE SPEC: `source_hygiene` cluster (A)

Status: draft for gate/ideate review. No code edits, no new apps — SPEC only.
Scope: fold 7 built apps + 4 queued (gate-accepted, unbuilt) proposals into ONE
survivor app `source_hygiene` with a `mode` param.

## 1. Overlap table (with file refs)

| # | Overlap | Apps involved | File refs |
|---|---|---|---|
| 1 | **URL-dedupe triplication (actually ×5).** Identical canonicalizer: lowercase scheme/host, drop fragment + `utm_*`/tracking params + trailing slash, same tracking-param block. | `search_pool` vs `source_rank` vs `source_notebook` (+ `citation_builder`, `fetch_queue` in cluster B — same copy) | `apps/search_pool/handler.py:39` (`_TRACKING_PARAMS`), `:86` (`def _canonical_url`) · `apps/source_rank/handler.py:25` (`_TRACKING_PARAMS`), `:69` (`def _normalize_url`) · `apps/source_notebook/handler.py:15` (`_TRACKING_PARAMS`), `:83` (`def _normalize_sources`) · `apps/citation_builder/handler.py:45` (`_DEFAULT_STRIP`), `:144` (`def _canonical_url`) · `apps/fetch_queue/handler.py:61` (`_TRACKING_PARAMS`), `:144` (`def _canonical_url`) |
| 2 | **Content-similarity clustering duplicated.** Shingle/token-overlap + threshold + canonical representative. `source_dedup` clusters *sources* by shingle Dice; `claim_cluster` (stays in cluster B) clusters *claims* by token overlap — same machinery, adjacent inputs. Survivor keeps one implementation, two entry shapes. | `source_dedup` (+ `claim_cluster`, cluster B, for the shared helper note) | `apps/source_dedup/handler.py:160` (`def _tokens`), `:170` (`def _shingles`), `:179` (`def _dice`) · `apps/claim_cluster/handler.py:163` (`def _tokens`), `:172` (`def _similarity`), `:181` (`def _cluster_claims`) |
| 3 | **Novelty counting assumes deduped input.** `search_pool` dedupes URLs, `source_dedup` collapses mirrors, but `source_diversity` / `source_rank` score whatever they are handed — a syndicated copy counted N times. No single gate owns "distinct". | `search_pool` + `source_dedup` + `source_diversity` + `source_rank` | `apps/source_dedup/handler.py:336-338` (canonical reps), `:348-361` (saturation/diversity/rank handoffs) · `apps/search_pool/handler.py:154` (collapse rows) |
| 4 | **Pairwise-comparison machinery ×2.** `source_compare` aligns two sources into agree/contradict/unique rows; queued `contradiction_map` parses claims into subject/attribute/polarity and flags exclusive pairs. Same pairwise-compare core, different granularity (source prose vs claim shape). | `source_compare` + queued `contradiction_map` | `apps/source_compare/manifest.py` (op `compare`, `agree/contradict/unique_a/unique_b` outputs) · `proposals/contradiction_map/SPEC.md` (subject/attribute/polarity/quantity shape, three flag rules) |
| 5 | **Single-vendor / echo detection ×2.** `provenance_check` resolves origin/cites links to roots per claim; `source_appraisal` flags single-vendor corroboration within one doc set; queued `source_load_map` inverts the index (source→claims). Three views of one question: "is this independent?". | `provenance_check` + `source_appraisal` + queued `source_load_map` | `apps/provenance_check/handler.py` (root resolution, echo_factor) · `apps/source_appraisal/handler.py` (`single_vendor_corroboration`) · `proposals/source_load_map/SPEC.md` (load-bearing sources, fragile claims, concentration) |
| 6 | **Queued `comparison_matrix` is an options×dimensions grid over the same evidence rows** (`claim_extract`/`claim_verdict`/`metric_reconcile` shapes). It needs hygiened, canonical sources or its cells inherit mirror-inflation — belongs as a mode here, not a standalone app. | queued `comparison_matrix` | `proposals/comparison_matrix/SPEC.md` (ops `set`/`add`/`matrix`, cell states supported\|contested\|unsupported\|empty) |
| 7 | **Queued `research_strategy` picks the recipe before the run** (question-type → app sequence). As a standalone app it is an offline template emitter; as a `strategy` mode of the hygiene gate it becomes the entry point that selects which hygiene modes to run. | queued `research_strategy` | `proposals/research_strategy/SPEC.md` (8-type taxonomy, evidence-shape checklist, recommended app sequence, stop criteria) |

## 2. Survivor design: `source_hygiene` (ONE app, `mode` param)

Control primitive (why this survivor is not just an offline template): it owns
the **canonical source registry** — the single authority that assigns canonical
ids. Every downstream handoff carries dedup-corrected ids, and the
`distinct_count` / `clean` outputs gate the pipeline (dirty registry blocks
rank/appraise/diversity passes). No other app may mint source ids.

Enriched manifest sketch:

```python
MANIFEST = {
    "app_id": "source_hygiene",
    "name": "Source Hygiene",
    "description": (
        "Single canonical-source gate for the research loop: pool, dedupe, "
        "rank, appraise, audit, lineage-check, compare and grid sources, "
        "emitting dedup-corrected canonical ids every downstream app consumes. "
        "Offline, stdlib, no I/O."
    ),
    "parameters": [
        {"name": "mode", "type": "string", "required": True,
         "enum": ["pool", "dedupe", "rank", "appraise", "diversity",
                  "provenance", "compare", "contradictions", "loadmap",
                  "matrix", "strategy"],
         "description": "Which hygiene pass to run (one per call)."},
        # shared caps
        {"name": "max_sources", "type": "integer", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "required": False, "default": 240},
        # per-mode inputs (only the selected mode's inputs are read)
        {"name": "sets_json", ...},        # pool
        {"name": "sources_json", ...},     # dedupe | rank | diversity | provenance
        {"name": "docs_json", ...},        # appraise | compare | contradictions
        {"name": "edges_json", ...},       # provenance (+loadmap rows)
        {"name": "options_json", ...},     # matrix (options×dimensions grid)
        {"name": "question", ...},         # strategy (classify + recipe)
    ],
    "outputs": [
        {"name": "success", ...}, {"name": "mode", ...},
        {"name": "canonical_ids", ...},   # THE control output: dedup-corrected ids
        {"name": "distinct_count", ...}, {"name": "clean", ...},
        {"name": "rows", ...},            # mode-specific capped rows
        {"name": "flags", ...},           # appraise/diversity/provenance/loadmap findings
        {"name": "handoff", ...},         # ready-to-paste next-app params
        {"name": "truncated", ...}, {"name": "error", ...},
    ],
}
```

Every mode and the user-visible capability it adds:

| Mode | Folded from | User-visible capability added |
|---|---|---|
| `pool` | `search_pool` | Unified deduped source list from N result sets + per-query yield |
| `dedupe` | `source_dedup` | Mirror-collapse: distinct count + canonical reps, corrected downstream ids |
| `rank` | `source_rank` | Authority/freshness-ranked list + best-source fetch hint |
| `appraise` | `source_appraisal` | Credibility tier + COI caveats per source |
| `diversity` | `source_diversity` | Balance verdict + gap-filling queries for skewed dimensions |
| `provenance` | `provenance_check` | Echo flag: independent-roots count per claim |
| `compare` | `source_compare` | Two-source agree/contradict alignment + has_conflict flag |
| `contradictions` | queued `contradiction_map` | Cross-claim mutual-exclusivity pairs + clean flag |
| `loadmap` | queued `source_load_map` | Load-bearing sources + fragile single-source claims + concentration score |
| `matrix` | queued `comparison_matrix` | Options×dimensions coverage grid + balanced flag, empty/contested cells named |
| `strategy` | queued `research_strategy` | Question-type → recommended hygiene-mode sequence + stop criteria |

Shared internals (one copy): `_canonical_url` (replacing the ×5 copies in
overlap row 1), `_shingles/_dice` token-overlap core (serving `dedupe`,
`compare`, `contradictions`), one tracking-param block, one tab-state registry
shape.

## 3. Deletion list (after survivor lands + sim smoke passes)

Delete these 7 app dirs entirely (`apps/<id>/manifest.py + handler.py`):

- `apps/source_dedup/`
- `apps/search_pool/`
- `apps/source_rank/`
- `apps/source_appraisal/`
- `apps/source_diversity/`
- `apps/provenance_check/`
- `apps/source_compare/`

## 4. Queued proposals to mark SUPERSEDED

- `proposals/contradiction_map/SPEC.md` → superseded by `source_hygiene(mode=contradictions)`; remove `queues/net.md:14` line.
- `proposals/source_load_map/SPEC.md` → superseded by `source_hygiene(mode=loadmap)`; remove `queues/net.md:15` line.
- `proposals/comparison_matrix/SPEC.md` → superseded by `source_hygiene(mode=matrix)`; remove `queues/net.md:16` line.
- `proposals/research_strategy/SPEC.md` → superseded by `source_hygiene(mode=strategy)`; remove `queues/net.md:4` line.

(SPEC status flips + queue-line removal are gate/ideate-owned; this SPEC only
records the mapping.)

## 5. Simulator checks (for implementation time, per agent.md binding)

Run via `tests/sim_observe.py` semantics — observe, don't assert; one smoke per
mode (11 smokes, may batch 2 modes per run per COORDINATION.md rule 1):

1. Manifest parses, `AppRegistry.scan_apps_directory` picks up `source_hygiene`, no core edits.
2. Per mode: open tab → execute with minimal representative input → READ full context → close. Observe: `success`, capped rows, `canonical_ids` stable across `pool→dedupe→rank` chaining (same input yields same canonical ids — the registry-authority property).
3. Observe `dedupe` mirror-collapse (syndicated copy collapses, `distinct_count` drops, downstream `diversity_json`-equivalent handoff carries canonical ids only).
4. Observe `contradictions` + `loadmap` + `matrix` + `strategy` each fire once on their queued-SPEC canonical example (exclusive pair; single-publisher cluster; gappy grid; causal-question recipe).
5. Observe caps path (`max_sources=1`, tiny `max_chars`) → `truncated=True`, no exception; malformed JSON → clean `success=False`, state unchanged.
6. Sim/runner parity: same action dict through simulator `_dispatch` and `AgentRunner` funnels through `AppTabManager.process_tab_operations`; own-tab state echo readable in `generate_interface` (≤50 lines).
