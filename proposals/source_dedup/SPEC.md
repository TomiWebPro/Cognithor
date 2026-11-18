# Proposal: `source_dedup` (net)

Status: accepted by gate (2026-11-18) — built by dept/net (commit 9769815) and merged to main by gate (2026-11-18); live in `apps/source_dedup/`, checked off in `BATCH-QUEUE.md` and listed in README (111 apps). See `proposals/README.md`.

## Purpose (the weakness)

The research loop has become good at *counting* evidence, but every novelty and
diversity signal keys on an **identifier** (source id or URL), not on the
**content behind it**. Concretely:

1. **Syndication fools every novelty gate.** `search_pool` dedupes URLs (per its
   SPEC), `evidence_saturation` counts novel vs repeat source/claim **ids**,
   `source_diversity` measures domain/outlet/year/type balance, and
   `source_rank` scores authority. When the same article is mirrored across
   three domains — or re-hosted with a new URL and a slightly different title —
   all four count it as three independent sources. The agent then reads and
   re-scores the same prose under different ids, paying for it in context on
   every turn (VISION.md lens #3, waste), and reports a robustness that does not
   exist.
2. **No content-level collapse exists.** `dup_code_scan` finds near-duplicate
   *functions*, not prose; `source_compare` finds contradictions between two
   sources, not that they are the same source; `relevance_score` scores one
   snippet against a query. Nothing clusters near-identical source text and
   names a canonical representative.
3. **The correction is improvised each turn.** Once an agent notices two tabs
   say the same thing, it hand-edits the batch it feeds to
   `evidence_saturation.record` and the list it feeds to `source_diversity`, so
   the downstream gates inherit whatever dedup the agent happened to do — an
   invisible, non-reproducible step.

`source_dedup` is a read-only, deterministic **content-level near-duplicate
collapser** for the research loop. Given a capped `sources_json` list of source
objects `{id, url?, title?, snippet?, text?, date?, type?}` (the `search_pool` /
`evidence_passage` / `source_notebook` shape), optionally wrapped as
`batches_json` (`{query, sources:[...]}` — the `evidence_saturation` shape), it
normalizes text, tokenizes word bigram/trigram shingles, computes Dice
similarity, unions sources above a threshold into clusters, picks a canonical
representative, and emits capped clusters, a deduplicated source list, a
`distinct_count`, a `clean` flag, and ready-to-paste handoffs that feed the
**existing** gates corrected data: a `evidence_saturation.record` batch with
collapsed ids, a `source_diversity` sources list of canonical reps, and a
`provenance_check`/`source_rank` focus hint on the dropped mirrors. `op=analyze`
scores supplied data, `op=record` appends a batch to tab state and re-scores,
`list`/`clear` manage it. Stdlib `json`/`re`, tab-state, no I/O, no execution,
no new shared helper.

Distinct from `search_pool` (URL dedup, no content comparison),
`source_diversity` (domain/outlet/year/type balance, not content identity),
`evidence_saturation` (novelty across batches by **id** — explicitly fooled by
the mirrors this app collapses), `source_rank` (per-source authority),
`source_compare` (pairwise contradictions, not equivalence),
`relevance_score` (one snippet vs a query) and `dup_code_scan` (code functions,
not research text).

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "source_dedup",
    "name": "Source Dedup",
    "description": (
        "Read-only content-level near-duplicate collapser for the research loop: "
        "normalize and shingle-compare capped source texts, cluster mirrors into "
        "canonical representatives, emit distinct counts, clusters and "
        "ready-to-paste evidence_saturation / source_diversity / source_rank "
        "handoffs with corrected (deduplicated) ids. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧬",
    "parameters": [
        {"name": "op", "type": "string", "description": "analyze|record|list|clear (default analyze). analyze scores supplied data; record appends a batch to tab state and re-scores.", "required": False, "default": "analyze", "enum": ["analyze", "record", "list", "clear"]},
        {"name": "sources_json", "type": "string", "description": "JSON list of {id,url?,title?,snippet?,text?,date?,type?} source objects (search_pool/evidence_passage/source_notebook shape).", "required": False, "default": "[]"},
        {"name": "batches_json", "type": "string", "description": "Optional JSON list of {query,sources:[...]} batches (evidence_saturation shape); each batch is deduped independently before handoff.", "required": False, "default": "[]"},
        {"name": "batch", "type": "string", "description": "A single {query,sources:[...]} batch JSON for op=record.", "required": False},
        {"name": "threshold", "type": "string", "description": "Dice similarity at/above which two sources are the same content (0.50-0.99, default 0.85). String: validated in handler.", "required": False, "default": "0.85"},
        {"name": "min_tokens", "type": "integer", "description": "Minimum normalized tokens for a source to be clusterable (1-20, default 12); shorter sources are left distinct but flagged thin.", "required": False, "default": 12},
        {"name": "max_sources", "type": "integer", "description": "Max sources compared per call (1-80, default 40).", "required": False, "default": 40},
        {"name": "max_clusters", "type": "integer", "description": "Max cluster rows emitted (1-30, default 15).", "required": False, "default": 15},
        {"name": "max_chars", "type": "integer", "description": "Per title/snippet/reason char cap (1-500, default 200).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op completed (finding duplicates is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "raw_count", "type": "integer", "description": "Sources supplied before collapse.", "required": False},
        {"name": "distinct_count", "type": "integer", "description": "Number of canonical representatives after collapse.", "required": False},
        {"name": "collapsed", "type": "integer", "description": "raw_count - distinct_count.", "required": False},
        {"name": "clusters", "type": "list", "description": "Capped [{canonical,member_ids,titles,similarity,reason}] rows, largest clusters first (tie: canonical id).", "required": False},
        {"name": "canonical_sources", "type": "list", "description": "Deduplicated source objects (canonical rep of each cluster) in original order.", "required": False},
        {"name": "duplicate_ids", "type": "list", "description": "Capped ids of non-canonical mirrors.", "required": False},
        {"name": "thin_ids", "type": "list", "description": "Capped ids skipped from clustering for too few tokens (never guessed equal).", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when no cluster had more than one member.", "required": True},
        {"name": "saturation_batch_json", "type": "string", "description": "Ready-to-paste evidence_saturation.record batch with canonical source ids only.", "required": False},
        {"name": "diversity_json", "type": "string", "description": "Ready-to-paste source_diversity sources_json of canonical reps (capped, sanitized).", "required": False},
        {"name": "focus_hint", "type": "string", "description": "Ready-to-paste source_rank / provenance_check params naming the canonical and one dropped mirror for verification.", "required": False},
        {"name": "search_hint", "type": "string", "description": "Ready-to-paste query_planner.add / web_search params to seek independent coverage when clean=false.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when sources/clusters/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, bad op/threshold/caps, empty sources.", "required": False},
    ],
    "config_schema": [
        {"name": "threshold", "type": "string", "label": "Similarity Threshold", "description": "Dice similarity for content equivalence (0.50-0.99, default 0.85).", "required": False, "default": "0.85"},
        {"name": "max_sources", "type": "integer", "label": "Max Sources", "description": "Max sources compared per call (1-80).", "required": False, "default": 40},
        {"name": "max_clusters", "type": "integer", "label": "Max Clusters", "description": "Max cluster rows emitted (1-30).", "required": False, "default": 15},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/reason char cap (1-500).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)

- Class `SourceDedupHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`/`collections`. No cross-app imports, no core edits, no
  file/shell/network I/O, no execution — it only *compares supplied text* and
  *emits params*.
- **State:** the last analyzed result plus recorded batches live in this app's
  own tab via `_update_tabs` (tab-authoritative — no new module global, no #115
  instance); `op=clear` resets. A `state_json` seed/transplant param may be
  added at build time for self-tab read-back (claim_cluster pattern). Harness
  keys trusted; caps via `ctx.get_app_config` (`_app_config_from`) with
  in-action fallback.
- **Normalization (deterministic):** for each source, concatenate `title` +
  `snippet` + `text`, strip tags/punctuation/digits, lowercase, collapse
  whitespace, drop a fixed English stopword set, then build word bigram+trigram
  shingle multisets. Sources with fewer than `min_tokens` normalized tokens go
  to `thin_ids` and are never clustered (never guessed equal). Similarity =
  sum of min shingle counts / sum of max shingle counts (Dice on multisets).
- **Clustering (deterministic):** compare all capped pairs, union with
  similarity >= `threshold`; emit connected components as clusters. Canonical
  = lowest original index (tie-break by id); `similarity` in a cluster = the
  minimum edge score that joined it, so a reported cluster is always internally
  consistent. Never merge across an explicit differing `date` year unless the
  texts are identical — a stated conservative guard against collapsing two
  genuine annual updates.
- **Handoffs:** `saturation_batch_json` = one `evidence_saturation.record`
  batch `{query, sources:[canonical ids], claims:[]}` (or one per supplied
  batch when `batches_json` is used — capped); `diversity_json` =
  `source_diversity.sources_json` of canonical reps with original metadata;
  `focus_hint` = a `source_rank`/`provenance_check` params sketch on the top
  cluster; `search_hint` = a `query_planner.add`/`web_search` sketch naming the
  duplicated topic when `clean=false`. An empty/thin result never fabricates a
  duplicate or a handoff.
- **generate_interface:** `interface.build_interface` — header
  `[source_dedup] (label)`, line `Sources: <n>  Distinct: <d>  Collapsed: <c>  Clean: <bool>`,
  capped `<canonical> <- <member_ids> (<similarity>) — <reason>` rows, capped
  `Drop:` / `Thin:` lines and a capped `Next:` line via `output.truncate_lines`
  (~50 lines). Empty hint: `execute with {"sources_json":[{...},...]}`.
- **get_action_summary:** `source_dedup: <op> -> sources=<n> distinct=<d> clean=<bool>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  network/file/shell I/O, no execution, no secrets; bounded
  sources/clusters/rows/chars; never mutates or runs another app. No new shared
  helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `source_dedup`,
   `evidence_saturation`, `source_diversity`, `source_rank`, `query_planner`.
2. `{"open_app":"source_dedup","params":{}}` → READ header + "provide sources_json" hint.
3. `analyze` four sources: `s1` and `s2` are the same article mirrored on two
   domains with ~90% identical prose; `s3`/`s4` are distinct topics → READ
   `raw_count=4`, `distinct_count=3`, `collapsed=1`, `clean=false`, one cluster
   `{canonical:s1, member_ids:[s2], similarity:...}`, `duplicate_ids=[s2]`.
4. READ `saturation_batch_json`, `diversity_json`, `focus_hint`, `search_hint`;
   paste the batch into `evidence_saturation.analyze` → READ the corrected
   novelty count (s2 no longer a novel source); paste `diversity_json` into
   `source_diversity` → READ a balanced report; paste `focus_hint` into
   `source_rank` → READ accepted params.
5. `batches_json` path: two batches each carrying the same three sources →
   READ each batch deduped independently and two corrected `record` batches.
6. Threshold path: `threshold="0.99"` → READ the mirror no longer clustered
   (`collapsed=0`, `clean=true`); `threshold="0.50"` with a loosely related
   source → READ a wider cluster and a lower `similarity`.
7. Thin path: a 5-token source → READ it in `thin_ids`, never in a cluster;
   identical prose but different `date` years → READ them kept distinct.
8. Edge/error: empty `sources_json` → READ clean `success=True` with
   `clean=true` and no handoffs; malformed `sources_json`, bad `op`, bad
   `threshold`, empty batch for `record` → each READ a clean `success=False`;
   `max_sources=2`, `max_clusters=1`, `max_chars=6` → READ `truncated=true`.
9. `op=record` a batch → READ the stored + re-scored result; `list` → READ it;
   `clear` → READ empty.
10. `{"list_tabs":true}` → confirm a single source-dedup tab; `{"close_tab":"<id>"}` → close it.

## Owning dept: **net**

Rationale: it is research-loop data hygiene beside `search_pool`,
`evidence_saturation`, `source_diversity` and `source_rank` — tab-state, stdlib,
no I/O, no execution, no new shared helper, and it emits params only. Queue
rank: **first in the net queue** (ahead of the still-pending `query_reformer`
and `counterevidence_plan` lines) — net's verification stack is deep, but
every novelty/diversity check trusts source ids, so syndicated copies inflate
the evidence base and are re-read on every turn. This cheap content-level
collapse is the correction the other gates implicitly assume. It does not
overlap `search_pool` (URL dedup), `source_diversity` (metadata balance),
`evidence_saturation` (id-based yield curve), `source_rank` (authority),
`source_compare` (contradictions), `relevance_score` (one snippet) or
`dup_code_scan` (code functions). Proposed by ideate 2026-11-18.
