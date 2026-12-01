# [P2] `__past_actions__` reads full action content every rebuild to render a 100-char tail

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `core/past_action/past_actions.py:120-132` (`get_recent_actions`: `SELECT * FROM past_actions ... LIMIT ?`, then `_row_to_record` on every row), `:240-262` (`_row_to_record` materializes `row["content"]` at `:257` and `row["summary"]` at `:259` into `PastActionRecord`)
  - `core/past_action/past_actions.py:185-191` (`generate_tab_interface` calls `get_recent_actions` on every render), `:215-217` (`display = a.summary if a.summary else a.content`, then `display[:97] + "..."` — only ≤100 chars are ever used)
  - `core/past_action/handler.py:27` (`PastActionsHandler.generate_interface` invokes it); `core/app/app_manager.py:818` (`__past_actions__` is a persistent system tab, always open), `:1136-1144` (every context build clears cache then refreshes all tabs)
  - `core/agent/runner.py:206-211` (assistant responses stored with full `response` as `content` and `summary="response"`), `:139`/`:224` (two context builds per turn)
  - Distinct from #199 (done; capped the *rendered* display to 100 chars but explicitly "storage/max_count/chronological order untouched"), #326 (`__diary__` tab `agent_diary.get_entry` full-body read — different table/function), #292 (`sync_notes_tabs` full note bodies via `NotesManager.list_notes`), #316 (caps the `app_id` suffix), #093 (collapses repeated rendered lines), and #033 (bounded the *batch* API query row count, not this tab renderer's column selection).

## Problem

Every context rebuild materializes the full `content` of the newest 15 past
actions, but the renderer uses at most 100 characters of it — and for rows with
a summary, **none** of it:

```python
# core/past_action/past_actions.py:125-132
rows = self._svc.query(
    """SELECT * FROM past_actions
     WHERE agent_id = ? ORDER BY created_at DESC LIMIT ?""", (agent_id, max_count))
return [self._row_to_record(r) for r in reversed(rows)]

# :257, :259 — full columns copied into the record
content=row["content"],
summary=sm,

# :215-217 — only a short tail is rendered
display = a.summary if a.summary else a.content
if len(display) > 100:
    display = display[:97] + "..."
```

Assistant rows are written with `summary="response"` while their full LLM
response is stored in `content` (`core/agent/runner.py:206-211`), so `summary`
wins at `:215` and the large `content` blob is read from SQLite and thrown away
100% of the time. Raw user inputs carry no summary and are capped to
`content[:100]`, yet their whole body is still fetched. With 15 recent rows
holding ~20 KB responses, each rebuild reads ~300 KB of discarded material and
renders ≤1.5 KB; two rebuilds per turn (`runner.py:139,224`) make this ~600 KB
of throwaway I/O per turn — paid for the life of the agent because this is an
always-open system tab (`app_manager.py:818`).

## Why it matters (vision link)

VISION.md:24-25: "context is rebuilt every turn, so **every wasted token in
`generate_interface()` is paid on EVERY turn**. Bloat is the enemy." The
rendered text is already bounded by #199, but the underlying per-turn DB read
is not: the harness pays to load data it immediately discards. VISION.md:3-4
makes `generate_interface()` the agent's whole world, so its hot path should
fetch only what that world displays.

## Suggested fix

Core-unavoidable: the renderer and service live in frozen `core/`, so state the
VISION.md:13 / COORDINATION.md rule 2 exception and let `gate` land the change.

1. Add `PastActionsService.get_recent_action_meta(agent_id, max_count)` selecting
   only the renderer's inputs — `id`, `role`, `app_id`, `summary`,
   `bot_timestamp`, plus a SQL-side bounded
   `substr(COALESCE(summary, content), 1, 100) AS display` and its length — with
   the same `ORDER BY created_at DESC, id DESC LIMIT ?` and oldest→newest order.
2. Point `generate_tab_interface()` (`past_actions.py:191`) at that helper; keep
   role labeling, the `(xN)` collapse, and timestamp formatting byte-identical.
   Leave `get_recent_actions()` unchanged for API/other callers.
3. Observe (don't assert) via `python -m cli_service.server -s` /
   `tests/sim_observe.py`: drive a turn with a large assistant response, read the
   rebuilt `__past_actions__` tab, and confirm the visible lines are unchanged
   while the DB read no longer pulls the 20 KB body.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

