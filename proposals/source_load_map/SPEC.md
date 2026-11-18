# Proposal: `source_load_map` (net)

Status: accepted by gate (2026-11-18) — queued in `queues/net.md`; not built yet. Queue rank: second in `queues/net.md` (behind the pending `contradiction_map`). See `proposals/README.md`.

## Purpose (the weakness)
The research loop can extract claims (`claim_extract`), appraise sources
(`source_appraisal`), group near-duplicate claims and count distinct sources per
cluster (`claim_cluster`), detect mutually exclusive claims
(`contradiction_map`, pending), judge one claim's evidence (`claim_verdict`),
and check answer citations (`answer_review`, `grounding_check`). What it lacks
is the **inverse view: source → the claims that lean on it**.

Agents therefore:

1. **Mistake an echo for corroboration.** `claim_cluster` calls a cluster
   "corroborated" at `>= min_sources` distinct source strings. If three
   differently-worded claims all trace back to one article — or to two domains
   of the same publisher — the count looks healthy while the whole conclusion
   rests on a single point of failure. `source_appraisal` flags single-vendor
   corroboration only *within one appraised document set*; it does not invert
   the index across claims.
2. **Cannot answer "if this source is wrong, what falls with it?".** There is
   no load-bearing-source signal, so an agent cannot prioritise which source
   to verify first or how wide the blast radius of discrediting one is.
3. **Do not hedge fragile claims.** A claim resting on exactly one independent
   source is stated with the same confidence as one with four; the distinction
   is re-derived by eye every turn (VISION.md lens #3), and a human stepping
   into the simulator sees a flat list of sourced claims with no fragility
   signal.

`source_load_map` is a deterministic offline **tab-state inverse index**:
register capped `{claim, source, org?}` rows (straight from
`claim_extract`/`evidence_matrix`/`source_notebook` shapes), normalize sources
(lowercase, strip scheme/`www`/trailing slash; optional `org` grouping folds
two domains of one publisher into one independent source), then build the
source→claims and claim→sources views. It flags **load-bearing sources**
(supporting `>= min_load` distinct claims) and **fragile claims** (`< min_sources`
independent sources), computes a concentration score (top source's share of
all claim-support edges), and emits a compact map plus ready-to-paste
`source_appraisal` / `counterevidence_plan` / `query_reformer` /
`answer_draft`-hedge handoffs. Read-only on other tabs, stdlib, no I/O; source
strings are data only and are never fetched.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "source_load_map",
    "name": "Source Load Map",
    "description": (
        "Per-agent tab-state inverse index of claims to their sources: flag "
        "load-bearing sources and fragile single-source claims, score source "
        "concentration, emit a compact map and ready-to-paste appraisal / "
        "counterevidence / query / hedge handoffs. Offline, stdlib, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🕸️",
    "parameters": [
        {"name": "op", "type": "string", "description": "map|add|list|clear (default map).", "required": False, "default": "map", "enum": ["map", "add", "list", "clear"]},
        {"name": "rows", "type": "list", "description": "For add: [{claim, source, org?, stance?}] rows (a JSON string is also accepted). Explicit rows seed/transplant state.", "required": False},
        {"name": "claim", "type": "string", "description": "Single claim text (add convenience, pairs with source).", "required": False},
        {"name": "source", "type": "string", "description": "Single source label/URL (add convenience).", "required": False},
        {"name": "org", "type": "string", "description": "Optional publisher/org; sources sharing a normalized org count as ONE independent source.", "required": False, "default": ""},
        {"name": "stance", "type": "string", "description": "Optional supports|contradicts|neutral; only supports rows feed load/fragility (default supports).", "required": False, "default": "supports", "enum": ["supports", "contradicts", "neutral"]},
        {"name": "min_load", "type": "integer", "description": "Distinct claims a source must support to be load-bearing (1-20).", "required": False, "default": 3},
        {"name": "min_sources", "type": "integer", "description": "Independent sources below which a claim is fragile (1-5).", "required": False, "default": 2},
        {"name": "max_rows", "type": "integer", "description": "Max evidence rows retained (1-200).", "required": False, "default": 80},
        {"name": "max_chars", "type": "integer", "description": "Per claim/source char cap (max 1000).", "required": False, "default": 300},
        {"name": "agent_id", "type": "string", "description": "State owner (trusted harness id injected by the runner).", "required": False, "default": ""},
        {"name": "state_seed", "type": "string", "description": "Optional JSON state seed; when given, overrides tab state (human transplant).", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "sources", "type": "list", "description": "Capped [{source, claim_count, claims, share, load_bearing}] rows, highest load first (map).", "required": False},
        {"name": "claims", "type": "list", "description": "Capped [{claim, sources, independent_count, fragile}] rows (map).", "required": False},
        {"name": "load_bearing", "type": "list", "description": "Capped [{source, claim_count, claims}] of sources at/above min_load distinct claims.", "required": False},
        {"name": "fragile_claims", "type": "list", "description": "Capped [{claim, independent_count, sources}] of claims below min_sources.", "required": False},
        {"name": "concentration", "type": "number", "description": "Top source's share of all claim-support edges (0..1); 1.0 = every claim leans on one source.", "required": False},
        {"name": "independent_claim_count", "type": "integer", "description": "Claims at/above min_sources independent sources.", "required": False},
        {"name": "single_source_claim_count", "type": "integer", "description": "Claims below min_sources independent sources.", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when no load-bearing source and no fragile claim were found.", "required": False},
        {"name": "report", "type": "string", "description": "Compact tab-readable map: load-bearing sources, fragile claims, concentration, counts.", "required": False},
        {"name": "appraisal_hint", "type": "string", "description": "Ready-to-paste source_appraisal params for the top load-bearing source (empty when clean).", "required": False},
        {"name": "search_hint", "type": "string", "description": "Ready-to-paste counterevidence_plan / query_reformer / web_search params to find independent corroboration.", "required": False},
        {"name": "hedge_hint", "type": "string", "description": "Ready-to-paste answer_draft hedge note for fragile claims.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when rows/claims/sources/text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on invalid op/stance, empty claim or source, bad caps or malformed JSON.", "required": False},
    ],
    "config_schema": [
        {"name": "min_load", "type": "integer", "label": "Min Load", "description": "Distinct claims for a load-bearing source (1-20).", "required": False, "default": 3},
        {"name": "min_sources", "type": "integer", "label": "Min Sources", "description": "Independent sources needed to not be fragile (1-5).", "required": False, "default": 2},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum evidence rows retained (1-200).", "required": False, "default": 80},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per claim/source char cap (max 1000).", "required": False, "default": 300},
    ],
}
```

## Handler plan (`handler.py`)
- Class `SourceLoadMapHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no I/O — sources are never fetched.
- **State:** canonical `rows` dict keyed by `agent_id`, each a capped list of
  `{claim, source, org, stance}` (the `claim_verdict`/`run_log` module-dict
  pattern). An explicit `rows`/`state_seed` param always wins so a human can
  seed/transplant state. Echo the current map to this app's own tab via
  `_update_tabs` under the same `_tab_label` so it survives the per-turn context
  rebuild. Harness keys are trusted/injected (issue #107); read caps via
  `ctx.get_app_config` with an in-action fallback.
- **Source normalization:** `lower(strip(url))`, drop scheme / `www.` / trailing
  `/`; when `org` is present use `org:<normalized>` as the independence key so
  two domains of one publisher collapse. Dedupe rows on `(claim_key,
  source_key)` (idempotent re-add).
- **Ops:** `add` registers capped rows (empty claim/source → clean error);
  `map` builds source→claims and claim→sources, counts distinct independent
  sources per claim, flags `load_bearing` (`>= min_load` distinct claims) and
  `fragile` (`< min_sources`), computes `concentration`, renders `report` and
  the three handoffs; `list` shows a sources overview; `clear` wipes state.
  Unknown op / bad stance / malformed JSON → clean `success=False` errors.
- **generate_interface:** `interface.build_interface` — header
  `[source_load_map] (label)`, `Sources: N  Claims: M  Load-bearing: L  Fragile: F
  Concentration: 0.xx`, capped `⚠ <source> → K claims` and `⚑ <claim> (1 source)`
  rows plus the handoff hints via `output.truncate_lines` (~50 lines). Empty
  hint: `execute with {"op":"add","claim":"...","source":"..."}`.
- **get_action_summary:** `source_load_map: <op> sources=N claims=M load=L fragile=F conc=0.xx`.
- **Safety:** deterministic, tab-state only, stdlib (`json`/`re`/`collections`),
  no writes, no network/file I/O, no execution, no secrets; bounded rows,
  claims, sources and chars. No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `source_load_map`.
2. `{"open_app": "source_load_map", "params": {}}` → READ header + "Not
   executed yet" hint.
3. `add` three rows whose claims differ but whose `source` is `"article-A"`,
   plus one claim citing two distinct sources → READ `Sources: 3  Claims: 4`.
4. `{"command":"execute","app_id":"source_load_map","action":{"op":"map"}}`
   → READ `⚠ article-A → 3 claims`, three `⚑ ... (1 source)` fragile rows,
   `Load-bearing: 1  Fragile: 3`, `Concentration: 0.75`, and non-empty
   `appraisal_hint` / `search_hint` / `hedge_hint`.
5. Re-`add` one duplicate row → READ unchanged counts (idempotent).
6. Re-`add` the three claims with `org: "acme"` on two of their sources →
   READ those sources collapse to one independence key; affected claims stay
   fragile, `concentration` rises.
7. `{"op":"map","min_load":10,"min_sources":1}` → READ `Load-bearing: 0`,
   `Fragile: 0`, `clean=true` and empty handoff hints.
8. `add` with empty `claim`, bad `stance`, or malformed `rows` JSON → READ
   clean `success=False` errors; `max_rows=2` on a 4-row state → READ
   `truncated=true`.
9. `{"list_tabs": true}` → confirm a single source-load-map tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **net**
Rationale: it is the source/evidence-analysis layer of the research loop,
beside `source_appraisal` (source credibility), `claim_cluster` (forward
claim→source counts) and `claim_verdict` (one claim's evidence) — tab-state
only, stdlib, no new shared helper. Queue rank: **second in `queues/net.md`** —
behind the pending `contradiction_map` (first): contradiction_map finds claims
that cannot both be true; this finds claims that all lean on one source, so
together they close the two ways apparent agreement misleads an agent
(false conflict and false corroboration). Distinct from `claim_cluster`
(groups near-duplicate claims, counts sources per cluster — forward direction),
`source_appraisal` (credibility tier + within-doc single-vendor check),
`claim_verdict` (one claim's evidence→verdict), `evidence_matrix`
(question×evidence stance matrix), `grounding_check` (quote→source), and
`citation_builder` (builds citations); none invert the index to surface
load-bearing sources, fragile claims or concentration. Proposed by ideate
2026-11-18.
