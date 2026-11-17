# Proposal: `source_diversity` (net)

Status: accepted by gate (2026-11-18) — built by dept/net and merged to main by gate (2026-11-18); live in `apps/source_diversity/`. See `proposals/README.md`.

## Purpose (the weakness)
The research loop now guards almost every dimension of *truth* except the
**shape of the evidence base itself**:

1. **Quality gates exist, diversity does not.** `search_pool` dedupes URLs,
   `source_rank` scores authority/freshness, `relevance_score` scores topical
   fit, `source_compare` finds contradictions, `grounding_check` verifies
   quotes, `answer_review` checks citation integrity. None asks "are all ten
   sources from the same outlet, the same year, the same country, or the same
   source type?" An agent can read ten agreeable pages from one blog, treat the
   agreement as robustness, and ship a confident answer built on an echo
   chamber. The failure is invisible in the simulator today — a human sees a
   tidy ranked source list, not the concentration behind it.
2. **No gap-filling hand-off.** When the base *is* skewed, nothing turns that
   observation into the next query. The agent either re-runs the same search
   phrasing (burning fetch budget on more of the same) or improvises a new
   query from scratch every turn (VISION.md lens #3 — every wasted token is
   paid on EVERY turn).
3. **Metadata is never audited.** `field_extract` can pull structured fields
   from prose, but source objects passed between apps (`source_notebook`,
   `evidence_matrix`) often carry only `url`/`title`; dates, outlets and source
   types are silently absent, so no downstream gate can even measure diversity.

`source_diversity` is a read-only, deterministic **evidence-base diversity
audit**: given a capped `sources_json` list of source objects
`{id, url, title?, date?, type?, outlet?, country?}`, derive the dimensions
`domain / outlet / year / type / country`, compute each dimension's top-value
share, flag concentration above a threshold, report `balanced` + an
`imbalance` level, list concrete `gaps`, and emit ready-to-paste
`query_planner.add_query` params to fill them. Tab-state, stdlib-only, fully
human-observable in the simulator. Distinct from `source_rank` (per-source
authority), `relevance_score` (per-result topical fit), `search_pool` (URL
dedup) and `source_compare` (pairwise agreement). No I/O, no new shared helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "source_diversity",
    "name": "Source Diversity",
    "description": (
        "Read-only evidence-base diversity audit for the research loop: derive "
        "domain/outlet/year/type/country dimensions from a capped source list, "
        "flag concentration, report balanced + imbalance, list gaps and emit "
        "ready-to-paste query_planner params to fill them. Offline, stdlib, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🌐",
    "parameters": [
        {"name": "op", "type": "string", "description": "audit|clear (default audit).", "required": False, "default": "audit", "enum": ["audit", "clear"]},
        {"name": "sources_json", "type": "string", "description": "JSON list of source objects {id, url, title?, date?, type?, outlet?, country?}. Primary input.", "required": False},
        {"name": "query", "type": "string", "description": "Research goal text stamped into each gap-filling query.", "required": False, "default": ""},
        {"name": "concentration_threshold", "type": "string", "description": "Flag a dimension when its top-value share >= this (0-1, default 0.5). String: validated/clamped in handler.", "required": False, "default": "0.5"},
        {"name": "max_sources", "type": "integer", "description": "Max source objects consumed (1-100).", "required": False, "default": 40},
        {"name": "max_field_chars", "type": "integer", "description": "Per derived-value/flag char cap (1-200).", "required": False, "default": 80},
        {"name": "max_gaps", "type": "integer", "description": "Max gap rows emitted (1-20).", "required": False, "default": 8},
        {"name": "max_chars", "type": "integer", "description": "Per query/reason char cap (max 1000).", "required": False, "default": 300},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when an audit completed (a skewed base is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "source_count", "type": "integer", "description": "Source objects consumed.", "required": False},
        {"name": "valid_count", "type": "integer", "description": "Sources with a parseable http(s) URL.", "required": False},
        {"name": "dimensions", "type": "dict", "description": "Per dimension {distinct, top, top_share, present} summary.", "required": False},
        {"name": "top_shares", "type": "dict", "description": "Dimension -> top-value share (0-1).", "required": False},
        {"name": "flags", "type": "list", "description": "Capped [{dimension, value, share, reason, severity}] concentration findings, high first.", "required": False},
        {"name": "flag_count", "type": "integer", "description": "Number of flags retained.", "required": False},
        {"name": "balanced", "type": "boolean", "description": "True when no flag fired.", "required": False},
        {"name": "imbalance", "type": "string", "description": "low|medium|high from the largest top-value share.", "required": False},
        {"name": "metadata_missing", "type": "dict", "description": "Field -> count of sources missing it (date/outlet/type/country).", "required": False},
        {"name": "gaps", "type": "list", "description": "Capped [{dimension, reason, query, hints}] rows.", "required": False},
        {"name": "gap_queries", "type": "list", "description": "Capped ready-to-paste query_planner add_query params objects.", "required": False},
        {"name": "planner_params", "type": "dict", "description": "Top gap as a ready-to-paste query_planner add_query params object.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when sources/fields/gaps were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/malformed sources_json, bad threshold or no valid URLs.", "required": False},
    ],
    "config_schema": [
        {"name": "max_sources", "type": "integer", "label": "Max Sources", "description": "Maximum source objects consumed (1-100).", "required": False, "default": 40},
        {"name": "max_field_chars", "type": "integer", "label": "Max Field Chars", "description": "Per derived-value/flag char cap (max 200).", "required": False, "default": 80},
        {"name": "concentration_threshold", "type": "string", "label": "Concentration Threshold", "description": "Top-value share that fires a flag (0-1, default 0.5).", "required": False, "default": "0.5"},
        {"name": "max_gaps", "type": "integer", "label": "Max Gaps", "description": "Maximum gap rows emitted (1-20).", "required": False, "default": 8},
    ],
}
```

## Handler plan (`handler.py`)
- Class `SourceDiversityHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no file/shell/network I/O, no writes.
- **State:** last audit summary echoed into this app's own tab via
  `_update_tabs` under the same `_tab_label` so it survives the per-turn
  context rebuild (the `grounding_check`/`field_extract` tab-authoritative
  pattern — no new #115 global). An explicit `sources_state` param wins for
  seed/transplant. Harness keys trusted/injected (#107); caps via
  `ctx.get_app_config` with an in-action fallback.
- **Input:** `op=audit` requires a JSON list `sources_json`; cap at
  `max_sources`. A non-list, a list with no dict entries, or a non-numeric /
  out-of-range `concentration_threshold` is a clean `success=False` error.
  Entries without a parseable `url` are counted in `invalid` and skipped; if
  none remain → clean error. `op=clear` resets the tab.
- **Dimensions (deterministic, stdlib `urllib.parse`/`re`):**
  - `domain` = `urlparse(url).hostname`, lowercased with a leading `www.` stripped.
  - `outlet` = explicit `outlet`, else `title` (char-capped), else `domain`.
  - `year` = first 4-digit year in explicit `date`, else `"unknown"`.
  - `type` = explicit `type` (case-folded), else a conservative suffix/keyword
    inference (`pdf`, `arxiv`, `github`, `news`, `blog`, `official`), else
    `"unknown"`.
  - `country` = explicit `country` (case-folded), else `"unknown"` (no
    heuristic guessing — unknown is reported as a metadata gap).
  - For each dimension count values; `distinct` = number of non-unknown values,
    `top`/`top_share` = most frequent value and `count/valid_count`. Store
    `metadata_missing[field]` = sources where the source field was absent.
- **Flags:** for each dimension, `top_share >= threshold` →
  `{dimension, value, share, reason, severity}`; `severity="high"` when share
  >= threshold + 0.2 (or >= 0.8), else `"medium"`. Also fire a `low_variety`
  flag when `valid_count >= 4` and a dimension has `distinct <= 2`.
  `balanced = (flags == [])`; `imbalance` = `high` if max share >= 0.8,
  `medium` if >= threshold, else `low`. Sort flags high → medium → low and
  cap at the per-dimension/finding budget.
- **Gaps:** one row per flag (plus a `metadata` row when fields are missing),
  with a `query` built from `query` + a dimension-specific fill phrase
  (e.g. domain → `(site:.edu OR site:.gov)`, year → `recent + older years`,
  type → `filetype:pdf OR official report`, country → `international sources`)
  and `hints` (e.g. `site:`, `after:`, `filetype:`). `gap_queries` =
  capped `{"op": "add_query", "query": <gap.query>, "hints": <gap.hints>}`
  objects for `query_planner`; `planner_params` = the first one.
- **generate_interface:** `interface.build_interface` — header
  `[source_diversity] (label)`, `Sources: <n>  Balanced: <yes/no>  Imbalance: <level>`,
  capped `dimension: top (share) [severity]` rows, capped `gap: <query>` rows
  and a `Next: <planner_params>` hint via `output.truncate_lines` (~50 lines).
  Empty hint: `execute with {"sources_json": "[{\"id\":\"s1\",\"url\":\"https://a.example/x\"},{\"id\":\"s2\",\"url\":\"https://a.example/y\",\"date\":\"2025-03-01\"}]", "query": "throughput benchmarks"}`.
- **get_action_summary:** `source_diversity: sources=<n> balanced=<yes/no> flags=<k>`.
- **Safety:** deterministic, read-only, stdlib only; no I/O, no writes, no
  execution, no secrets; bounded sources/fields/gaps/chars, URLs parsed (never
  fetched). Never mutates a tab other than its own. No new shared helper
  (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `source_diversity`.
2. `{"open_app": "source_diversity", "params": {}}` → READ header + "Not executed
   yet" hint.
3. `audit` with 6 sources all on `a.example`, all from 2025, all `type=blog` →
   READ `balanced=false`, `imbalance=high`, `flags` for domain/year/type with
   `share=1.0`, `top_shares`, `gaps` and a `planner_params` sketch.
4. Add one `.gov` 2026 PDF source → READ domain/year/type shares drop and a
   lower-severity or cleared flag as the threshold is crossed.
5. `{"concentration_threshold": "0.9"}` → READ fewer flags; `"1.5"` → READ a
   clean `success=False` error (out-of-range threshold).
6. Omit `date`/`outlet`/`type`/`country` on every source → READ
   `metadata_missing` counts and a `metadata` gap.
7. `{"sources_json": "not json"}`, a JSON object instead of list, and a list
   with no valid http(s) URLs → READ clean `success=False` errors.
8. `{"max_sources": 1}` / `{"max_field_chars": 4}` / `{"max_gaps": 1}` on a
   6-source input → READ `truncated=True` and capped values.
9. Paste `planner_params` into `query_planner` (`op=add_query`) → READ the gap
   query queued; `{"op": "clear"}` → header reset.
10. `{"list_tabs": true}` → confirm `_update_tabs` kept a single diversity tab;
    `{"close_tab": "<id>"}` → close loop.

## Owning dept: **net**
Rationale: it is the missing evidence-base robustness gate of the research
loop, beside `source_rank`/`relevance_score`/`grounding_check`/`source_compare`
— offline, stdlib, tab-state, no new shared helper, and it stops agents
mistaking an echo chamber for consensus.
Queue rank: **first in the net queue** — net is fully built/idle, and this is
the last research-quality blind spot: every other gate scores sources
individually or in pairs, so a skewed *set* still passes the whole pipeline.
Distinct from `source_rank` (authority), `relevance_score` (topical fit),
`search_pool` (dedup) and `source_compare` (pairwise agreement).
