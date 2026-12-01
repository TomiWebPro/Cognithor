# [P1] `memory_search` silently scans only the newest 100 entries per tier and reports no matches

- Status: done
- Area: leverage
- Found: 2026-11-27 by cognithor-app-audit-a (app-usefulness review of `memory_search`)
- App/core paths:
  - `apps/memory_search/handler.py:85` — `per_tier_cap = min(max(max_results * 5, 50), 500)`, so the *default* `max_results=20` scans only 100 rows per tier.
  - `apps/memory_search/handler.py:87-88` — the cap is passed to `ctx.get_memory_tiers(agent_id, tier, per_tier_cap)` for every tier.
  - `core/app/app_manager.py:298-319` — notes are sorted newest-first then `rows[:limit]`; diary is `ORDER BY date DESC, id DESC` and sliced `entries[:limit]`; both discard older entries before `memory_search` ever sees them.
  - `apps/memory_search/handler.py:90-95,105-119` — `match_count` counts only the scanned window; `truncated` is set only when a snippet is cut or `max_results` is exceeded, never when the scan window bound the result.
  - `apps/memory_search/manifest.py:54-79` — `config_schema` exposes `max_results`, `snippet_chars` and `tiers`, but no setting for the per-tier scan depth.

## Problem

`memory_search` is advertised as full-text search across all of the agent's
memory tiers (`manifest.py:4-9`), but it only reads a bounded, newest-first
window of each tier:

```python
# apps/memory_search/handler.py:85-88
per_tier_cap = min(max(max_results * 5, 50), 500)   # 100 at the default
for tier in tiers:
    for label, text, created in ctx.get_memory_tiers(agent_id, tier, per_tier_cap):
```

With the default `max_results=20`, `per_tier_cap = 100`. Core sorts notes and
diary newest-first and slices to that limit (`app_manager.py:301-303,313-315`),
so any note or diary entry older than the newest 100 is never examined. Concrete
reproduction: seed 120 diary entries where only entry #20 contains the token
`zebra`, then execute `memory_search` with `{"query":"zebra"}`. The result is
`{"success": true, "match_count": 0, "matches": [], "truncated": false}` — a
confident false negative. The agent concludes the memory does not exist and
re-answers from guesswork, which is exactly the wrong-turn cost this app exists
to avoid.

Raising `max_results` to 100 widens the window to 500, but that also raises the
result cap and the persisted/rendered snippet volume (see #278), and there is no
way to widen the scan independently. Crucially, `truncated` is not set when the
scan window binds (`:90-95,103`), so neither the model nor the human in the
simulator can tell the answer is incomplete.

This is distinct from the open issues on this app: #278 is about the *render*
cost of returned snippets, #423 is about which fields are searchable in core's
tuple shape, and #134/#143 (done) were about private `_svc` raw SQL. None of
them address bounded pre-filtering with no completeness signal.

## Why it matters (vision link)

`VISION.md:22-23` — a human must be able to step into the agent's shoes; a human
looking at the diary tab sees the older entry, while the agent's search says it
does not exist. `VISION.md:12-15` — growth is extension-only, and the fix is
app-local (the core accessor already supports a caller-supplied `limit`). An app
whose core promise is "search my memory" silently ignoring 90% of a typical
diary is a capability defect, not a style nit.

## Suggested fix

One session, app-shaped, no `core/` edit:

1. In `apps/memory_search/handler.py`, add a declared config `per_tier_cap`
   (integer, default 100, max 500) in `manifest.py:54-79` and read it in
   `MemorySearchHandler.execute` (`:171-179`) alongside `max_results`.
2. In `search_memory` (`:85`), use that config value instead of deriving the
   cap from `max_results`.
3. In the tier loop (`:87-103`), if any tier returns exactly `per_tier_cap`
   rows, set `truncated = True` so the existing `showing N` hint on the
   `Matches:` line (`:141-142`) tells the agent the scan may have stopped short.
   Do not add a new line to `generate_interface()`.
4. Observe, don't assert: in `python -m cli_service.server -s`, seed >100 diary
   entries with a unique token in an older one, search for it, and confirm the
   result now reports `truncated: true`; confirm a normal small-memory search is
   byte-for-byte unchanged.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

