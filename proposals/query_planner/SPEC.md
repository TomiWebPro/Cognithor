# Proposal: `query_planner` (net)

Status: accepted by gate (2026-11-17) — built by dept/net and merged to main by gate (2026-11-17); live in `apps/query_planner/`. See `proposals/README.md`.

## Purpose (the weakness)
The research loop now has an app for every *step after* a query is chosen —
`web_search` → `fetch_url` → `html_to_text` → `claim_extract` →
`source_notebook` → `evidence_matrix` → `stage_digest`. But the **front of the
loop is unplanned**: `web_search` has no memory of what was already queried, and
no app decomposes a research goal into sub-queries or tracks which angle has
been searched. In practice agents:

1. **Repeat themselves** — re-run the same (or a trivially varied) query several
   times across turns because nothing records the query ledger, burning network
   calls and context.
2. **Never decompose** — a broad goal ("why did X fail?") is issued as one vague
   query instead of a covered set of sub-queries with site/term hints, so whole
   angles stay unexplored while the loop spins.
3. **Cannot pick the next move** — `evidence_matrix` reports *gaps in evidence*,
   but there is no mapping from a gap to a concrete, de-duplicated next query to
   run. The agent improvises, often duplicating earlier work.

`query_planner` is a per-agent **search plan** held entirely in tab state: set a
goal, add de-duplicated sub-queries (with optional `site:`/`term:` hints), mark
each `pending` / `answered` / `deadend`, and ask for `next` — which emits the
highest-priority pending query plus a ready-to-run `web_search` params sketch.
`coverage` reports answered/pending/deadend counts. It is deliberately distinct
from `evidence_matrix` (synthesis over *evidence*, not over *queries*) and from
mem's `task_board` (a generic checklist): this app plans **searches** and
prevents duplicate queries. No network/filesystem I/O — deterministic and fully
human-observable in the simulator.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "query_planner",
    "name": "Query Planner",
    "description": (
        "Per-agent research search plan in tab state: decompose a goal into "
        "de-duplicated sub-queries, track coverage and emit the next query as "
        "ready-to-run web_search params. No network or filesystem I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔎",
    "parameters": [
        {"name": "op", "type": "string", "description": "set_goal|add_query|mark|dedupe|next|coverage|clear (default coverage).", "required": False, "default": "coverage", "enum": ["set_goal", "add_query", "mark", "dedupe", "next", "coverage", "clear"]},
        {"name": "goal", "type": "string", "description": "Research goal text for op=set_goal.", "required": False},
        {"name": "query", "type": "string", "description": "Sub-query text for op=add_query.", "required": False},
        {"name": "hints", "type": "string", "description": "Comma-separated site:/term: hints for op=add_query.", "required": False, "default": ""},
        {"name": "index", "type": "integer", "description": "1-based query row for op=mark.", "required": False},
        {"name": "status", "type": "string", "description": "pending|answered|deadend for op=mark (default answered).", "required": False, "default": "answered", "enum": ["pending", "answered", "deadend"]},
        {"name": "queries", "type": "list", "description": "Seed [{text, hints, status}] list when opening/init.", "required": False},
        {"name": "max_queries", "type": "integer", "description": "Query cap (max 30).", "required": False, "default": 12},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "goal", "type": "string", "description": "Current research goal.", "required": False},
        {"name": "queries", "type": "list", "description": "Capped [{text, hints, status}] rows.", "required": True},
        {"name": "query_count", "type": "integer", "description": "Number of queries.", "required": True},
        {"name": "coverage", "type": "string", "description": "Compact counts: answered=N pending=N deadend=N total=N.", "required": False},
        {"name": "next_query", "type": "string", "description": "Text of the first pending query (op=next).", "required": False},
        {"name": "next_params", "type": "object", "description": "Ready-to-run web_search params sketch, e.g. {\"query\": \"...\"} (op=next).", "required": False},
        {"name": "error", "type": "string", "description": "Error on invalid op/index, empty text or duplicate query.", "required": False},
    ],
    "config_schema": [
        {"name": "max_queries", "type": "integer", "label": "Max Queries", "description": "Maximum sub-queries kept (1-30).", "required": False, "default": 12},
        {"name": "max_text_chars", "type": "integer", "label": "Max Text Chars", "description": "Per goal/query/hints text cap (max 500).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)
- Class `QueryPlannerHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no I/O.
- **State:** `goal` (str) and `queries` (list of
  `{"text": str, "hints": str, "status": str}`) are read from `params`; after
  each mutating op the handler returns `_update_tabs` that rewrites this app's
  own tab params with the new state under the same `_tab_label` (same pattern
  as `task_board`/`source_notebook`/`evidence_matrix`), so the plan survives the
  per-turn context rebuild. Per-agent, per-tab — no shared mutable state.
- **Dedupe key:** normalized query = stripped, casefolded, whitespace-collapsed
  text. `add_query` rejects a duplicate of an existing query with a clean
  `success=False` error (state unchanged); `dedupe` merges the `hints` of
  duplicate rows into the first occurrence and drops the rest. This is the
  concrete guard against repeated queries.
- **execute(params):** load/seed state; clamp caps; apply `op`:
  - `set_goal` → set `goal` (reject empty),
  - `add_query` → append `{"text, hints, status": "pending"}` (validate text,
    cap text/hints, enforce `max_queries`),
  - `mark` → set `status` of the 1-based `index` (validate enum),
  - `dedupe` → merge/drop duplicate rows,
  - `next` → no mutation; pick the first `pending` query in insertion order and
    set `next_query` + `next_params` = `{"query": text}` (plus a
    `site:`/`term:` hint folded into the query string when present),
  - `coverage` → no mutation; compute `coverage` counts,
  - `clear` → empty state.
  Empty text, out-of-range index, invalid enum or an unknown op →
  `success=False, error`, state unchanged.
- **generate_interface:** `interface.build_interface` — header
  `[query_planner] (label)`, a `Goal: ...` line, a `Coverage: ...` line, a
  `Next: <query>` line, then numbered `status text (hints)` rows via
  `output.truncate_lines` (cap ~25 lines). Empty hint:
  `execute with {"op": "add_query", "query": "..."}`.
- **get_action_summary:** `query_planner: <op> -> coverage=<...>, next=<query>`.
- **Safety:** deterministic, in-memory-only (tab state), bounded queries/text,
  no secrets, no network, no filesystem. No new shared helper required.

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `query_planner`.
2. `{"open_app": "query_planner", "params": {}}` → READ context: header +
   `Coverage: answered=0 pending=0 deadend=0 total=0` + "Not executed yet" hint.
3. `{"command": "execute", "app_id": "query_planner", "action": {"op": "set_goal", "goal": "why did X fail?"}}`
   → READ the goal in the tab.
4. Add three sub-queries, e.g. `{"op": "add_query", "query": "X release notes", "hints": "site:example.com"}`,
   then `{"op": "add_query", "query": "X error 42"}` and one more → READ three
   `pending` rows and `total=3`.
5. Re-add the first query with different case/spacing → READ clean
   `success=False` duplicate error, row count unchanged; `{"op": "dedupe"}` →
   READ row count stable.
6. `{"op": "mark", "index": 1, "status": "answered"}` → READ
   `answered=1 pending=2`.
7. `{"op": "next"}` → READ `next_query` = the first still-pending query and a
   `next_params` `{"query": ...}` sketch ready to paste into `web_search`.
8. `{"op": "mark", "index": 99}` → READ clean `success=False` error, plan
   unchanged; `{"op": "clear"}` → READ empty plan.
9. `{"list_tabs": true}` → confirm `_update_tabs` kept a single planner tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **net**
Rationale: it is the search-planning front-end of the research loop beside
`web_search`/`html_to_text`/`source_notebook`/`evidence_matrix`, needs no new
shared helper, and is offline/tab-state only. Queue rank: **first in the net
queue** — net is fully built/idle; de-duplicated query planning is the missing
piece that stops research loops from re-running the same searches and gives
`evidence_matrix` gaps a concrete next query to execute.
