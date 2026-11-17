# Proposal: `source_notebook` (net)

Status: accepted by gate (2026-11-17) — built by dept/net and merged to main by gate (2026-11-17); live in `apps/source_notebook/`. See `proposals/README.md`.

## Purpose (the weakness)
The research loop is `web_search` → `fetch_url` → `html_to_text` → synthesize.
`html_to_text` (queued) will finally give the agent a readable page and a
concrete list of outbound links. But across turns the agent still has **no
evidence ledger**: it forgets which URLs it already read, which claim each
source supports, and what quote backs it. So it re-fetches the same pages,
contradicts itself, and produces answers with no traceable citations.
`task_board` tracks *steps*, not *evidence*; memory tiers are prose, not a
citation table.

`source_notebook` is a tiny per-agent evidence table held **entirely in tab
state**: add a source `{url, title, claim, quote, tags}`, dedupe by normalized
URL, mark visited, list, and build a citation-ready synthesis draft. No I/O —
fully human-observable in the simulator. It is the "remember + synthesize"
layer that completes the research loop `html_to_text` starts.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "source_notebook",
    "name": "Source Notebook",
    "description": "Per-agent research evidence ledger in tab state: add/dedupe/visit sources with claims and quotes, then build a citation-ready draft.",
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📚",
    "parameters": [
        {"name": "op", "type": "string", "description": "add|visit|remove|list|draft|clear (default list).", "required": False, "default": "list", "enum": ["add", "visit", "remove", "list", "draft", "clear"]},
        {"name": "url", "type": "string", "description": "Source URL (dedupe key) for op=add/visit.", "required": False},
        {"name": "title", "type": "string", "description": "Short source title for op=add.", "required": False},
        {"name": "claim", "type": "string", "description": "What this source supports, for op=add.", "required": False},
        {"name": "quote", "type": "string", "description": "Short supporting quote for op=add.", "required": False},
        {"name": "tags", "type": "string", "description": "Comma-separated tags for op=add.", "required": False},
        {"name": "index", "type": "integer", "description": "1-based source row for op=visit/remove.", "required": False},
        {"name": "draft_title", "type": "string", "description": "Heading for op=draft.", "required": False, "default": "Findings"},
        {"name": "max_sources", "type": "integer", "description": "Source cap (max 50).", "required": False, "default": 25},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "sources", "type": "list", "description": "Current capped [{url, title, claim, quote, tags, visited}] rows.", "required": True},
        {"name": "total", "type": "integer", "description": "Number of sources.", "required": True},
        {"name": "visited_count", "type": "integer", "description": "Sources marked visited.", "required": False},
        {"name": "duplicate", "type": "boolean", "description": "True when op=add matched an existing URL.", "required": False},
        {"name": "next_unvisited", "type": "string", "description": "URL of the first unvisited source (next to fetch).", "required": False},
        {"name": "draft", "type": "string", "description": "Citation-ready synthesis draft for op=draft.", "required": False},
        {"name": "error", "type": "string", "description": "Error on invalid op/index/url.", "required": False},
    ],
}
```

## Handler plan (`handler.py`)
- Class `SourceNotebookHandler(AppHandler)`; imports only `AppHandler` +
  `apps._lib` (`interface`, `output`). No cross-app imports, no core edits,
  no I/O.
- **State:** `sources` (list of row dicts) and config are read from `params`;
  after every mutating op the handler returns `_update_tabs` rewriting this
  app's own tab params with the new `sources` under the same `_tab_label`, so
  the ledger survives the per-turn context rebuild. Per-agent, per-tab — no
  shared mutable state.
- **URL dedupe key:** `urllib.parse.urlsplit`, lowercase scheme/host, strip
  fragment and trailing `/`, drop `utm_*`/tracking query params — so two
  spellings of the same page collapse. Reject empty/non-http(s) URL on add.
- **execute(params):** load/seed `sources`; apply `op`:
  - `add` → if key exists set `duplicate=True` (leave row intact, optionally
    merge tags), else append a new row (reject empty url); cap `max_sources`,
    cap each field length (url 300, title 120, claim 240, quote 240, tags 120),
  - `visit` → set `visited=True` on 1-based `index` (or on `url`),
  - `remove` → drop 1-based `index`,
  - `clear` → empty list,
  - `list` → no mutation,
  - `draft` → build a compact markdown draft: heading, one numbered citation
    line per source `[n] title — url`, a `Claim: ... / Quote: ...` block, and
    a `(unvisited)` marker; cap with `output.truncate_text`.
  Compute `total`, `visited_count`, `next_unvisited`; return result plus
  `_update_tabs`. Out-of-range index → `success=False, error`, no mutation.
- **generate_interface:** `interface.build_interface` — header
  `[source_notebook] (label)`, `Sources: total (visited_count visited)`, a
  compact numbered row list (`[x]/[ ]`, host, claim snippet) via
  `output.truncate_lines(max_lines~20)`, `Next: <next_unvisited>`, or the draft
  when last op was `draft`. Empty hint: `execute with {"op": "add", "url": "..."}`.
- **get_action_summary:** `source_notebook: <op> -> total, visited_count visited`.
- **Safety:** deterministic, in-memory tab state only, no secrets, no network,
  no filesystem, bounded rows/fields.

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → agent menu → install/enable `source_notebook`.
2. `{"open_app": "source_notebook", "params": {}}` → READ context:
   `Sources: 0 (0 visited)`, `Next: (none)`.
3. `{"command": "execute", "app_id": "source_notebook", "action": {"op": "add", "url": "https://example.org/a", "title": "Article A", "claim": "X is true", "quote": "X is true because..."}}`
   → READ: row 1 `[ ] example.org — X is true`, `Next: https://example.org/a`.
4. Add the same URL with a trailing slash + fragment → observe `duplicate=true`
   and still one row; add two more distinct sources.
5. `{"op": "visit", "index": 1}` → READ `1 visited`, `Next:` moves to source 2.
6. `{"op": "draft", "draft_title": "Findings"}` → READ a numbered citation list
   with claim/quote blocks and an `(unvisited)` marker.
7. `{"op": "remove", "index": 2}` then `{"op": "done"}-style invalid index 99`
   → observe clean `success=False` error with the ledger unchanged;
   `{"op": "clear"}` → READ empty.
8. `{"list_tabs": true}` → confirm `_update_tabs` kept a single notebook tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **net**
Rationale: it lives in the web/research pipeline beside `web_search`,
`fetch_url`, `feed_reader`, `http_api` and the queued `html_to_text`, consuming
their URLs/links and producing the synthesis input. Pure transformation, no new
shared dependency. Queue rank: **second, immediately after `html_to_text`** —
`html_to_text` supplies clean text and the link set; `source_notebook` is the
evidence + citation layer that turns those into an answer, so it should be
built right after it.
