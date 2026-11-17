# Proposal: `source_rank` (net)

Status: accepted by gate (2026-11-17) — built by dept/net and merged to main by gate (2026-11-17); live in `apps/source_rank/`. See `proposals/README.md`.

## Purpose (the weakness)
The research loop is
`query_planner` → `web_search`/`fetch_url` → `html_to_text` → `claim_extract` →
`source_notebook` → `evidence_matrix` → `answer_draft`. It is strong at
*gathering* and *synthesising* but weak at **choosing which sources to trust and
read first**. After a search returns a dozen hits, agents:

1. **Read sources in arbitrary order** — the raw result list is unranked; the
   agent either fetches everything (burning turns and context) or picks by gut
   feel, re-reading the same result list each turn.
2. **Ignore authority and freshness signals** — a `.gov`/`.edu` page, an HTTPS
   URL, a recent publication date and a reputable domain are exactly the cues
   that matter, but nothing scores them consistently, so an authoritative recent
   source can be cited below a stale blog post.
3. **Re-visit duplicates** — three results from the same domain, or the same URL
   with tracking parameters, are treated as three independent sources, inflating
   confidence in `evidence_matrix` and `answer_draft`.

`source_rank` is a deterministic, offline **source prioritizer**: given a list of
sources (`{url, title?, snippet?, date?}`), it normalizes/deduplicates URLs,
scores authority (HTTPS, domain suffix, configurable trusted-domain allowlist),
freshness (recency of an optional date against a reference date) and completeness
(presence of title/snippet/date), and emits a capped ranked list with per-source
`score`, `reasons` and a `best` ready-to-paste `fetch_url`/`web_search` params
sketch for the top hit. It is distinct from `query_planner` (plans *searches*),
`claim_extract` (mines claims from text), `source_notebook` (stores visited
evidence) and `evidence_matrix`/`answer_draft` (synthesis). Pure stdlib
(`urllib.parse`, `re`, `datetime`), tab-state only, no network/filesystem I/O,
bounded and fully human-observable in the simulator.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "source_rank",
    "name": "Source Rank",
    "description": (
        "Offline source prioritizer for research loops: normalize/dedupe URLs, "
        "score authority (HTTPS, domain suffix, trusted domains), freshness and "
        "metadata completeness, emit a capped ranked list with reasons and a "
        "ready-to-paste fetch_params sketch for the best source. No I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🏅",
    "parameters": [
        {"name": "sources", "type": "list", "description": "[{url, title?, snippet?, date?}] rows to rank (primary offline path).", "required": False},
        {"name": "reference_date", "type": "string", "description": "ISO date 'YYYY-MM-DD' freshness is measured against (default: fixed epoch 2026-01-01 for determinism).", "required": False, "default": "2026-01-01"},
        {"name": "trusted_domains", "type": "string", "description": "Comma-separated trusted domain suffixes (e.g. nasa.gov,nih.gov).", "required": False, "default": ""},
        {"name": "freshness_days", "type": "integer", "description": "Age in days beyond which freshness credit is zero (max 3650).", "required": False, "default": 365},
        {"name": "max_sources", "type": "integer", "description": "Cap on ranked rows emitted (max 30).", "required": False, "default": 12},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when at least one valid source was ranked.", "required": True},
        {"name": "ranked", "type": "list", "description": "Capped [{url, domain, score, reasons}] rows, highest first.", "required": True},
        {"name": "rank_count", "type": "integer", "description": "Number of ranked rows emitted.", "required": True},
        {"name": "duplicates", "type": "integer", "description": "Number of duplicate URLs/domains collapsed.", "required": False},
        {"name": "best", "type": "object", "description": "Top source {url, score, reasons}.", "required": False},
        {"name": "fetch_params", "type": "object", "description": "Ready-to-paste fetch_url params for the best source, e.g. {\"url\": \"...\"}.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when ranked rows or input were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/invalid sources or bad reference_date.", "required": False},
    ],
    "config_schema": [
        {"name": "max_sources", "type": "integer", "label": "Max Sources", "description": "Maximum ranked rows emitted (1-30).", "required": False, "default": 12},
        {"name": "trusted_domains", "type": "string", "label": "Trusted Domains", "description": "Comma-separated trusted domain suffixes.", "required": False, "default": ""},
        {"name": "max_url_chars", "type": "integer", "label": "Max URL Chars", "description": "Per URL/title/snippet char cap (max 1000).", "required": False, "default": 300},
    ],
}
```

## Handler plan (`handler.py`)
- Class `SourceRankHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no shell/network/filesystem I/O.
- **Input:** `sources` list from `params` (the offline/human path); each row may
  carry `{url, title?, snippet?, date?}`. Empty list → clean `success=False`
  error. Cap text fields via `output.truncate_text(max_url_chars)`. No live-tab
  read needed here — the agent feeds the `web_search` result rows explicitly
  (optionally captured into a `handoff_card` first).
- **Normalize / dedupe:** use `urllib.parse.urlsplit` to lowercase scheme/host,
  strip fragment, drop `utm_*`/tracking params from the query, and drop a
  trailing slash; skip rows with no http(s) URL. Collapse rows with the same
  normalized URL (merge tags/reasons) and count them in `duplicates`; also
  collapse repeated registrable domains to at most one row (highest score wins)
  so a single site cannot dominate. Derive `domain` from the host.
- **Score (deterministic, no I/O):** start at 0 and add weighted points with a
  matching `reason` string for each signal:
  - `https` scheme;
  - suffix in `.gov`/`.edu`/`.org` (gov/edu highest);
  - host ends with any `trusted_domains` suffix;
  - `date` parses as ISO and is recent relative to `reference_date`
    (linear credit decaying to 0 at `freshness_days`; older → no credit but no
    penalty beyond losing the credit);
  - presence of `title` and `snippet` (completeness bonus).
  Clamp score to a small integer range; stable sort by score desc, then URL asc
  for reproducibility. Cap at `max_sources`, set `truncated` if input/rows were
  capped.
- **best / fetch_params:** `best = ranked[0]`; `fetch_params = {"url": best.url}`
  (ready to paste as a `fetch_url` execute action). If no valid source survives
  dedupe → clean `success=False` error.
- **Result:** `success`, `ranked`, `rank_count`, `duplicates`, `best`,
  `fetch_params`, `truncated`, and `past_action_summary`. Execution is read into
  `_update_tabs` self-tab rewrite when `_tab_label` is present (standard
  pattern).
- **generate_interface:** `interface.build_interface` — header
  `[source_rank] (label)`, `Ranked: N  duplicates=D`, a `Best: <domain> score=N`
  / `Fetch: <url>` line, then capped numbered `domain  score  reasons` rows via
  `output.truncate_lines` (~25 lines). Empty hint:
  `execute with {"sources": [{"url": "https://…", "date": "2026-…"}]}`.
- **get_action_summary:** `source_rank: ranked=N best=<domain> dup=D`.
- **Safety:** deterministic, stdlib only; offline/tab-state — no network,
  filesystem, shell or secrets; bounded sources/fields/chars; no new shared
  helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `source_rank`.
2. `{"open_app": "source_rank", "params": {}}` → READ header + "Not executed
   yet" hint.
3. `{"command": "execute", "app_id": "source_rank", "action": {"sources": [
   {"url": "https://www.nasa.gov/a", "title": "A", "date": "2025-11-01"},
   {"url": "http://random-blog.example/post", "title": "B"},
   {"url": "https://university.edu/study", "date": "2020-01-01"}]}}`
   → READ ranked rows with the NASA/edu sources above the stale blog, each with
   a `score` and human-readable `reasons`; `best` = top row and a `fetch_params`
   JSON `{"url": "…"}` ready to paste into `fetch_url`.
4. Repeat with two URLs that differ only by `utm_source` and a trailing slash →
   READ `duplicates=1` and one merged row; repeat with two URLs from the same
   domain → READ only the higher-scoring one survives.
5. `{"reference_date": "2026-11-17", "freshness_days": 30}` on a 2025-dated
   source → READ no freshness reason (older source loses freshness credit); a
   recent one keeps it.
6. `{"trusted_domains": "nasa.gov"}` → READ the trusted-domain reason appears
   and that source rises in the ranking.
7. `{"sources": []}` → READ clean `success=false`; `{"sources": [{"url": "not-a-url"}]}`
   → READ clean error; `{"reference_date": "garbage"}` → READ clean error.
8. More than `max_sources` rows with `max_sources: 2` → READ `truncated=true`
   and exactly two ranked rows.
9. `{"list_tabs": true}` → confirm `_update_tabs` kept a single ranker tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **net**
Rationale: it is the source-selection front of the research loop beside net's
`query_planner`/`web_search`/`html_to_text`/`source_notebook`/`evidence_matrix`/
`answer_draft`, uses the same offline tab-state pattern as `query_planner`, and
needs no new shared helper. Queue rank: **first in the net queue** — net is fully
built/idle; this closes the "which source first?" gap so agents read
authoritative, recent, deduplicated sources in priority order instead of
re-reading and re-fetching raw result lists every turn, and it hands straight to
`fetch_url` via `fetch_params`.
