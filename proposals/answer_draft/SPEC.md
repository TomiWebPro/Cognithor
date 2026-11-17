# Proposal: `answer_draft` (net)

Status: accepted by gate (2026-11-17) — built by dept/net and merged to main by gate (2026-11-17); live in `apps/answer_draft/`. See `proposals/README.md`.

## Purpose (the weakness)
The research loop now has an app for every *step*: `query_planner` →
`web_search` → `fetch_url` → `html_to_text` → `claim_extract` →
`source_notebook` → `evidence_matrix` → `stage_digest`. But it has **no
deliverable step**: nothing assembles the collected claims and evidence into the
answer the user actually asked for. In practice agents:

1. **Improvise the final answer** — after `evidence_matrix` reports readiness,
   the agent re-reads bulky claim/source tabs and writes the answer freehand in
   its own turn, so the write-up is reconstructed from scratch every turn and
   drifts between turns.
2. **Lose citation linkage** — `source_notebook` stores sources and
   `evidence_matrix` attaches stances, but there is no stable `[n]` citation map
   from a sentence in the answer back to a numbered source; sources are cited
   loosely or not at all.
3. **Ship unsupported claims** — nothing flags a claim that has no resolvable
   source, so a confident-but-uncited claim reads the same as a well-supported
   one; `evidence_matrix` gaps stay invisible in the final text.

`answer_draft` is a per-agent, tab-state **cited-answer composer**: register
numbered sources, add claims bound to source ids, and `render` a compact answer
with inline `[n]` citations, a source list, and an explicit `unsupported` flag
for claims whose sources don't resolve. It is deliberately distinct from
`stage_digest` (which *observes pipeline stage state*, not prose) and from
`handoff_card` (a variable store, not a deliverable). Input is explicit offline
params; an optional live-tab read of `evidence_matrix`/`source_notebook` fields
uses the already-accepted `_lib/tabs.py` helper with an offline fallback. No
network/filesystem I/O — deterministic and human-observable in the simulator.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "answer_draft",
    "name": "Answer Draft",
    "description": (
        "Per-agent tab-state cited-answer composer: register numbered sources, "
        "add claims bound to source ids, render a compact answer with inline "
        "[n] citations and an unsupported-claim flag. No network or filesystem I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📝",
    "parameters": [
        {"name": "op", "type": "string", "description": "init|add_source|add_claim|render|clear (default render).", "required": False, "default": "render", "enum": ["init", "add_source", "add_claim", "render", "clear"]},
        {"name": "title", "type": "string", "description": "Answer title/question for op=init.", "required": False},
        {"name": "source_id", "type": "string", "description": "Short source id (e.g. S1) for op=add_source.", "required": False},
        {"name": "url", "type": "string", "description": "Source URL for op=add_source.", "required": False},
        {"name": "source_title", "type": "string", "description": "Human source title for op=add_source.", "required": False},
        {"name": "claim", "type": "string", "description": "Claim sentence for op=add_claim.", "required": False},
        {"name": "source_ids", "type": "string", "description": "Comma-separated source ids a claim cites (op=add_claim).", "required": False, "default": ""},
        {"name": "sources", "type": "list", "description": "Seed [{id,url,title}] list when opening/init.", "required": False},
        {"name": "claims", "type": "list", "description": "Seed [{text,source_ids}] list when opening/init.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent whose open tabs are read for the optional live path.", "required": False},
        {"name": "tab_label", "type": "string", "description": "Open tab label to read evidence fields from (live path).", "required": False},
        {"name": "max_claims", "type": "integer", "description": "Claim cap (max 30).", "required": False, "default": 12},
        {"name": "max_sources", "type": "integer", "description": "Source cap (max 30).", "required": False, "default": 12},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "title", "type": "string", "description": "Current answer title.", "required": False},
        {"name": "draft", "type": "string", "description": "Capped rendered answer with inline [n] citations and a numbered source list (op=render).", "required": False},
        {"name": "claim_count", "type": "integer", "description": "Number of claims.", "required": True},
        {"name": "source_count", "type": "integer", "description": "Number of sources.", "required": True},
        {"name": "unsupported", "type": "list", "description": "1-based indexes of claims with no resolvable source id.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when the rendered draft was capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on invalid op, empty text, missing id or duplicate source.", "required": False},
    ],
    "config_schema": [
        {"name": "max_claims", "type": "integer", "label": "Max Claims", "description": "Maximum claim rows kept (1-30).", "required": False, "default": 12},
        {"name": "max_sources", "type": "integer", "label": "Max Sources", "description": "Maximum source rows kept (1-30).", "required": False, "default": 12},
        {"name": "max_draft_chars", "type": "integer", "label": "Max Draft Chars", "description": "Rendered answer char cap (max 4000).", "required": False, "default": 2000},
    ],
}
```

## Handler plan (`handler.py`)
- Class `AnswerDraftHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no I/O.
- **State:** `title` (str), `sources` (list of `{id, url, title}`) and `claims`
  (list of `{text, source_ids}`) are read from `params`; after each mutating op
  the handler returns `_update_tabs` rewriting this app's own tab params with
  the new state under the same `_tab_label` (the `query_planner`/`evidence_matrix`
  pattern), so the draft survives the per-turn context rebuild. Per-agent,
  per-tab — no shared mutable state.
- **init** → set `title`, seed `sources`/`claims` when provided; reject empty.
- **add_source** → append `{id, url, title}`; de-duplicate on normalized `id`
  (and on `url`); cap at `max_sources`; empty `id` → clean `success=False` error.
- **add_claim** → append `{text, source_ids}`; cap `max_claims`; cap text via
  `output.truncate_text`; empty `text` → clean error.
- **render** → no mutation. Build a numbered source list (`[1] title — url`),
  then each claim's text with inline `[n]` markers for each resolvable
  `source_id`; a claim with no resolvable source is tagged `[unsupported]` and
  its 1-based index is added to `unsupported`. Compose `draft` and cap with
  `output.truncate_lines` (set `truncated`). The optional live path: when
  `agent_id` + `tab_label` are given and the accepted `apps/_lib/tabs.py`
  helper is available, read only allowlisted fields (`claim`, `source_id`,
  `url`, `stance`) from an open `evidence_matrix`/`source_notebook` tab into
  sources/claims before rendering; otherwise render from the explicit state —
  no new helper is requested.
- **clear** → empty state.
- **generate_interface:** `interface.build_interface` — header
  `[answer_draft] (label)`, a `Title: ...` line, `Sources: N  Claims: N 
  Unsupported: N`, the rendered `draft` (capped ~25 lines via
  `output.truncate_lines`), and an `unsupported: [...]` line. Empty hint:
  `execute with {"op": "add_claim", "claim": "...", "source_ids": "S1"}`.
- **get_action_summary:** `answer_draft: <op> -> claims=N sources=N unsupported=N`.
- **Safety:** deterministic, tab-state only, read-only on other tabs; no
  writes to files, no shell, no network, no secrets; bounded claims/sources/
  chars. Relies on the already-accepted `_lib/tabs.py` request in
  `proposals/_lib-requests.md` (gate owns `_lib/`); no *new* shared helper.

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `answer_draft`.
2. `{"open_app": "answer_draft", "params": {}}` → READ header + `Sources: 0 
   Claims: 0  Unsupported: 0` + "Not executed yet" hint.
3. `{"command": "execute", "app_id": "answer_draft", "action": {"op": "init", "title": "Why did X fail?"}}`
   → READ the title in the tab.
4. Add two sources: `{"op": "add_source", "source_id": "S1", "url": "https://example.com/a", "source_title": "Release notes"}`
   and a second `S2`; re-add `S1` → READ clean `success=False` duplicate error,
   `Sources: 2`.
5. Add claims: `{"op": "add_claim", "claim": "X fails on v2.", "source_ids": "S1"}`
   and `{"op": "add_claim", "claim": "Unaffirmed rumor.", "source_ids": ""}`.
6. `{"op": "render"}` → READ `draft` with `X fails on v2. [1]`, a numbered
   source list `[1] Release notes — https://example.com/a`, and
   `unsupported: [2]` for the uncited claim.
7. Live path: run `evidence_matrix`/`source_notebook` first (open tabs), then
   `{"op": "render", "agent_id": "<id>", "tab_label": "<label>"}` → READ the
   allowlisted fields folded into the draft (offline state remains the fallback
   when live tabs are unavailable).
8. `{"op": "add_claim", "claim": ""}` and `{"op": "bogus"}` → READ clean
   `success=False` errors, draft state unchanged; `{"op": "clear"}` → READ empty.
9. `{"list_tabs": true}` → confirm `_update_tabs` kept a single draft tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **net**
Rationale: it is the deliverable front-end of the research loop beside
`source_notebook`/`evidence_matrix`/`stage_digest`, is offline/tab-state only,
and needs no new shared helper. Queue rank: **first in the net queue** — net is
fully built/idle; cited-answer assembly is the missing step that turns collected
evidence into the answer the user actually receives, instead of an improvised
per-turn write-up with loose citations and hidden unsupported claims.
