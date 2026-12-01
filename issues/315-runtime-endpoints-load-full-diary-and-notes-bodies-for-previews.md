# [P2] Runtime-inspection endpoints load every full diary/note body just to render a 200-char preview

- Status: done
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `api_service/routers/agents_router.py:44-45`, `:68-70` — `list_agents_runtime` batch-loads all diary rows and all notes for every agent
  - `api_service/routers/agents_router.py:147-151`, `:137-142` — `_build_runtime` (`GET /agents/{agent_id}/runtime`) loads all diary rows and all notes for one agent
  - `core/diary/diary_service.py:95-110` (`list_entries`) and `:112-125` (`batch_list_entries`) — `SELECT * FROM agent_diary ...` with **no `LIMIT`**
  - `core/diary/diary_service.py:52-77` — diary rows are append-only; a day's `content` grows without bound
  - `core/notes/notes_handler.py:88-92` (`list_notes`) and `:94-107` (`batch_list_notes`) — `SELECT * FROM agent_notes ...` with no `LIMIT`

## Problem

Both runtime-inspection endpoints fetch complete rows — including the full
`content` column — only to compute a count and a 200-character preview:

```python
# api_service/routers/agents_router.py:147-151
entries = diary_svc.list_entries(agent.agent_id)      # SELECT * — every row, every full body
result["diary_count"] = len(entries) if entries else 0
result["latest_diary"] = entries[0].content[:200] if entries else None
```

`DiaryService.list_entries` (`core/diary/diary_service.py:95-110`) and
`batch_list_entries` (`:112-125`) have no `LIMIT`, and diary content is
append-only (`:52-77`), so one row can reach megabytes. With `D` daily rows of
average size `C`, `GET /agents/{id}/runtime` transfers and materializes roughly
`D × C` characters to produce ~205 characters of output. `GET /agents/runtime`
does the same across every agent at once via `batch_list_entries` / `batch_list_notes`
(`agents_router.py:44-45`). The notes path (`:61-66`, `:137-142`) has the identical
shape: `list_notes` / `batch_list_notes` return full note bodies, of which only
`[:200]` is rendered and the rest discarded.

This is a separate call site from the already-open #203: that issue covers the
`list_diary` **command** in `core/agent/runner.py` / `sim_agent_service/simulator.py`
and its injection into `__past_actions__`. A builder implementing #203's
`limit=` fix in those two dispatch callers would leave these API inspection paths
unbounded. Done #033 fixed the analogous unbounded *past-actions* batch fetch but
did not touch diary or notes.

## Why it matters (vision link)

VISION.md:24-25: "context is rebuilt every turn, so **every wasted token … is
paid on EVERY turn**. Bloat is the enemy." The same lean-and-fast principle
applies to the operator inspection surface: `GET /agents/runtime` is called to
give a human a quick view of all agents, and scanning megabytes of append-only
diary/note bodies per request for a count and a preview defeats that purpose.

## Suggested fix

1. Add bounded readers to the services: `DiaryService.count_entries(agent_id)`
   (`SELECT COUNT(*)`) and `get_latest_entry(agent_id)`
   (`... ORDER BY date DESC LIMIT 1`), plus batched equivalents for the
   multi-agent endpoint; add per-agent `LIMIT 1` / count variants to
   `NotesManager` for the preview case. Reusing the `limit=` parameter #203 adds
   to `list_entries` is acceptable if the batched path gets the same cap.
2. In `api_service/routers/agents_router.py:44-45,68-70,137-142,147-151`, use the
   count + latest helpers. Keep the response shape byte-identical
   (`diary_count`, `latest_diary`, `notes`, `notes_count`).
3. Verify by observation (agent.md rule #1), not assertions: seed several large
   daily diary entries and notes, call `GET /agents/{id}/runtime` and
   `GET /agents/runtime`, and READ the responses — counts and 200-char previews
   must be unchanged while the queries now touch one row per agent plus a count.
   No app-shaped fix exists (this is the operator inspection surface, not an
   installable app), so keep the change in `api_service` plus minimal bounded
   service helpers.

## Builder notes
Verified on main 2026-12-02: fix present + targeted smokes green.

