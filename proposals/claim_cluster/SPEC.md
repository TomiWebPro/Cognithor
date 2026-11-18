# Proposal: `claim_cluster` (net)

Status: accepted by gate (2026-11-18) — built by dept/net and merged to main by gate (2026-11-18); live in `apps/claim_cluster/`. See `proposals/README.md`.

## Purpose (the weakness)
The research loop can mine claims, weigh a single claim's evidence and map a
question's evidence, but it cannot answer **"what do my sources actually agree
on?"**:

1. **`claim_extract` is single-text.** It dedupes claims inside one passage; two
   paraphrases that came from different sources stay as two rows forever, so the
   agent re-reads and re-judges the same fact on every turn (context is rebuilt
   every turn — VISION.md lens #3, waste).
2. **`claim_verdict` is one claim at a time.** It needs an evidence list with
   stances supplied up front; it does not group near-duplicate claims first, and
   it has no notion of "only one source said this" (thin corroboration) — a
   single-source claim can ship as settled fact.
3. **`evidence_matrix` keys on questions, not claims.** Conflicts are flagged
   within a question row; a contradiction split across two wordings of a claim
   in two sources is invisible until `answer_review` (which only checks citation
   resolution, not cross-source agreement).
4. **`source_compare` is limited to two cached docs** and `provenance_check`
   follows citation lineage; neither clusters the full set of extracted claims,
   nor emits the next hand-off.

`claim_cluster` is a deterministic, offline **cross-source claim clustering and
consensus** app for the research loop: register a capped set of claims tagged
`{id, text, source, stance?}` (e.g. `claim_extract` output from several sources),
then cluster near-duplicates by normalized token-overlap similarity and emit a
capped `clusters` list with a representative, member ids, distinct sources,
`single|corroborated|contested` verdict, conflict flag, and ready-to-paste
`claim_verdict` evidence params per cluster plus an `answer_draft` topic hint.
Stdlib `json`/`re`, tab-state, no I/O, fully human-observable in the simulator.
Distinct from `claim_extract` (one text, no sources), `claim_verdict` (one claim's
supplied evidence), `evidence_matrix` (question-keyed), `source_compare` (two
docs) and `provenance_check` (citation lineage). No new shared helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "claim_cluster",
    "name": "Claim Cluster",
    "description": (
        "Deterministic offline cross-source claim clustering and consensus for "
        "the research loop: group near-duplicate source-tagged claims by "
        "normalized token overlap, emit capped clusters with representative, "
        "distinct sources, single/corroborated/contested verdict and ready-to-"
        "paste claim_verdict evidence params plus an answer_draft topic hint. "
        "Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧬",
    "parameters": [
        {"name": "op", "type": "string", "description": "add|cluster|list|get|clear (default cluster). add registers claims; cluster runs on the registry or on inline claims_json.", "required": False, "default": "cluster", "enum": ["add", "cluster", "list", "get", "clear"]},
        {"name": "claims_json", "type": "string", "description": "JSON list of {id, text, source, stance?} claims for op=add, or an inline one-shot set for op=cluster. stance in supports|contradicts|neutral (default supports).", "required": False, "default": "[]"},
        {"name": "id", "type": "string", "description": "Cluster id for op=get.", "required": False, "default": ""},
        {"name": "claims_state", "type": "string", "description": "Capped JSON seed/transplant of the claim registry; wins over tab state when supplied.", "required": False},
        {"name": "threshold", "type": "number", "description": "Minimum token-overlap similarity to join a cluster (0-1, default 0.55).", "required": False, "default": 0.55},
        {"name": "min_sources", "type": "integer", "description": "Distinct sources needed for 'corroborated' (1-10, default 2).", "required": False, "default": 2},
        {"name": "max_claims", "type": "integer", "description": "Max registered claims (1-200, default 80).", "required": False, "default": 80},
        {"name": "max_clusters", "type": "integer", "description": "Max emitted clusters (1-60, default 25).", "required": False, "default": 25},
        {"name": "max_members", "type": "integer", "description": "Max members listed per cluster (1-20, default 8).", "required": False, "default": 8},
        {"name": "max_chars", "type": "integer", "description": "Per representative/reason char cap (1-1000, default 240).", "required": False, "default": 240},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when claims parsed and clustering completed (empty/contested are valid results).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "claim_count", "type": "integer", "description": "Claims considered (capped).", "required": False},
        {"name": "cluster_count", "type": "integer", "description": "Clusters emitted (capped).", "required": False},
        {"name": "clusters", "type": "list", "description": "Capped [{id, representative, member_ids, sources, source_count, stances, verdict, conflict, score}] rows sorted by source_count then score.", "required": False},
        {"name": "corroborated_count", "type": "integer", "description": "Clusters with >= min_sources distinct sources and no conflict.", "required": False},
        {"name": "contested_count", "type": "integer", "description": "Clusters holding both supports and contradicts stances.", "required": False},
        {"name": "single_source_count", "type": "integer", "description": "Clusters whose distinct-source count is 1.", "required": False},
        {"name": "verdict_params", "type": "list", "description": "Ready-to-paste claim_verdict params per cluster: {op:'set', name:<cluster id>, evidence:[{source, stance, confidence}], then_evaluate:true} (capped).", "required": False},
        {"name": "draft_hint", "type": "string", "description": "Ready-to-paste answer_draft add_claim params sketch for the top corroborated cluster's representative (empty when none).", "required": False},
        {"name": "claims", "type": "list", "description": "Capped [{id, source, stance}] rows for op=list.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when claims/clusters/members/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, bad stance, non-object claim or bad threshold.", "required": False},
    ],
    "config_schema": [
        {"name": "threshold", "type": "number", "label": "Similarity Threshold", "description": "Min token-overlap to join a cluster (0-1).", "required": False, "default": 0.55},
        {"name": "min_sources", "type": "integer", "label": "Min Sources", "description": "Distinct sources for 'corroborated' (1-10).", "required": False, "default": 2},
        {"name": "max_claims", "type": "integer", "label": "Max Claims", "description": "Maximum registered claims (1-200).", "required": False, "default": 80},
        {"name": "max_clusters", "type": "integer", "label": "Max Clusters", "description": "Maximum clusters emitted (1-60).", "required": False, "default": 25},
    ],
}
```

## Handler plan (`handler.py`)
- Class `ClaimClusterHandler(AppHandler)`; imports only
   `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
   No cross-app imports, no core edits, no file/shell/network I/O, no writes to
   other tabs.
- **State:** claims are echoed into this app's own tab via `_update_tabs` (the
   `handoff_card`/`grounding_check` tab-authoritative pattern — no new #115
   global). An explicit `claims_state` param wins for seed/transplant;
   `op=clear` resets (or drops one `id`). Harness keys trusted/injected (#107);
   caps via `ctx.get_app_config` with an in-action fallback.
- **Input:** `claims_json` must parse to a list of objects with non-empty
   string `id`, `text`, `source`; `stance` must be one of
   `supports|contradicts|neutral` (default `supports`). A malformed list, a
   non-object row, a bad stance or an out-of-range threshold is a clean
   `success=False` error. All strings are char-capped on ingest.
- **Similarity:** normalize each `text` (lowercase, split on non-alphanumerics,
   drop a small fixed stopword set), then compute Jaccard token overlap against
   a cluster's representative; deterministic, no external libs. `threshold` is
   validated in [0,1] with a NaN guard.
- **Clustering:** greedy, in sorted-`id` order: assign a claim to the first
   existing cluster whose representative similarity >= `threshold`, else open a
   new cluster; store one capped member row per claim. `source_count` is the
   number of distinct `source` values; `conflict` is true when the cluster holds
   both `supports` and `contradicts`; `verdict` is `contested` on conflict,
   `corroborated` when `source_count >= min_sources`, else `single`. `score` is
   the mean intra-cluster similarity. `representative` is the char-capped text
   of the smallest-id member. Capped at `max_clusters`/`max_members`.
- **Hand-off:** each cluster gets `verdict_params =
   {"op":"set","name":<cluster id>,"evidence":[{source, stance, confidence}],
   "then_evaluate":true}` (confidence `0.8` corroborated, `0.5` single, `0.6`
   contested, capped) — a direct paste into `claim_verdict`. `draft_hint` is a
   ready-to-paste `answer_draft` `add_claim` sketch using the top corroborated
   cluster's representative + its sources (empty when none). None of the
   downstream apps are imported.
- **generate_interface:** `interface.build_interface` — header
   `[claim_cluster] (label)`, `Claims: <n>  Clusters: <k>  Corroborated: <c>
   Contested: <x>  Single: <s>`, capped `cid [verdict] src=<n> rep=<text>` rows
   and a `Next: <verdict_params[0]>` hint via `output.truncate_lines` (~50
   lines). Empty hint:
   `execute with {"op":"add","claims_json":"[{\"id\":\"c1\",\"text\":\"Revenue rose 12%\",\"source\":\"S1\"}]"}`.
- **get_action_summary:** `claim_cluster: claims=<n> clusters=<k> contested=<x>`.
- **Safety:** deterministic, read-only, stdlib only (`json`/`re`); no I/O, no
   writes, no execution, no network, no secrets (all text is char-capped and
   echoed only into capped rows). Bounded claims/clusters/members/chars; never
   mutates a tab other than its own. No new shared helper (reuses
   `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `claim_cluster`.
2. `{"open_app":"claim_cluster","params":{}}` → READ header + "Not executed yet"
   hint.
3. `{"op":"add","claims_json":"[{\"id\":\"c1\",\"text\":\"Revenue rose 12% in Q3\",\"source\":\"S1\"},{\"id\":\"c2\",\"text\":\"Q3 revenue grew twelve percent\",\"source\":\"S2\"},{\"id\":\"c3\",\"text\":\"Revenue fell 12% in Q3\",\"source\":\"S3\",\"stance\":\"contradicts\"}]"}` →
   READ `claim_count=3`, the three rows via `{"op":"list"}`.
4. `{"op":"cluster"}` → READ `clusters` grouping c1+c2 (corroborated,
   `source_count=2`) and a contesting c3 row, `contested_count>=1`,
   `corroborated_count>=1`, capped `verdict_params`, and a `draft_hint` for the
   corroborated representative.
5. Paste `verdict_params[0]` into `claim_verdict` → READ evidence evaluated;
   paste `draft_hint` into `answer_draft` → READ the claim added (hand-off checks).
6. `{"threshold":0.95}` on the same set → READ more (smaller) clusters;
   `{"threshold":0.1}` → READ fewer/larger clusters.
7. `{"min_sources":3}` → READ the two-source cluster drop from `corroborated`
   to `single` and `single_source_count` rise.
8. `{"claims_json":"[...]"}` inline on `op=cluster` with no registry → READ a
   one-shot cluster result without persisting rows.
9. `{"claims_json":"not json"}`, a claim with `stance:"maybe"`, and
   `{"threshold":1.7}` → READ clean `success=False` errors with state unchanged.
10. `{"max_clusters":1}` / `{"max_members":1}` / `{"max_chars":30}` → READ
    `truncated=true` and capped rows; `{"op":"clear"}` → header reset.
11. `{"list_tabs":true}` → confirm `_update_tabs` kept a single cluster tab;
    `{"close_tab":"<id>"}` → close loop.

## Owning dept: **net**
Rationale: it is the missing consensus step of the research loop, beside
`claim_extract` (single-text mining), `claim_verdict` (one claim's evidence),
`evidence_matrix` (question-keyed evidence), `source_compare` (two docs) and
`provenance_check` (citation lineage) — deterministic stdlib, tab-state, no I/O,
no new shared helper. Queue rank: **first in the net queue** — net is fully
built/idle (last build `evidence_passage`, run 49) and every existing net app
collects, scores or verifies a claim in isolation, so a paraphrase repeated in
five sources is still five rows and a single-source claim is indistinguishable
from a corroborated one before `answer_draft` ships it. This is the cheap
dedupe-and-consensus gate that turns already-extracted source-tagged claims into
clusters with a corroboration verdict and a ready-to-paste `claim_verdict`
hand-off. Distinct from `claim_verdict` (verdict from supplied evidence) and
`claim_extract` (no cross-source grouping). Proposed by ideate 2026-11-18;
pending gate acceptance / not built.
