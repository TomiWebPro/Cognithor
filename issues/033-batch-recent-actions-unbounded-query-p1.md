# [P1] (Inventive) `batch_get_recent_actions` scans all agent history rows instead of per-agent capped query

- Status: open
- Area: waste
- Found: 2026-11-16 by cognithor-audit (run #current)
- App/core paths:
  - `core/past_action/past_actions.py:115-150` (`batch_get_recent_actions`)
  - `api_service/routers/agents_router.py:43` (caller)
  - `core/past_action/past_actions.py:95-113` (`get_recent_actions`, correctly LIMITed per agent)

## Problem
`PastActionsService.batch_get_recent_actions(agent_ids, max_count)` issues a single query that fetches **all** past action rows for the requested agents, ordered by `created_at DESC`, with no `LIMIT`:

```python
rows = self._svc.query(
    f"""SELECT * FROM past_actions
     WHERE agent_id IN ({placeholders})
     ORDER BY created_at DESC""",
    agent_ids,
)
...
for r in rows:
    aid = r["agent_id"]
    if aid in grouped and len(grouped[aid]) < max_count:
        grouped[aid].append(self._row_to_record(r))
```

(`core/past_action/past_actions.py:128-147`). The per-agent cap is applied only in Python after reading every row. As agent histories grow, this performs unnecessary DB I/O and materializes large result sets even when only a few recent actions per agent are needed (current API caller requests 5: `api_service/routers/agents_router.py:43`).

## Why it matters (vision link)
VISION.md emphasizes "Lean and fast" and that bloat/waste compounds; context/state work runs frequently and should avoid avoidable full-history scans. This is an unrequested optimization: bounding the query to the needed rows reduces latency and memory pressure without changing visible behavior.

## Suggested fix
In one session, make the batch fetch return only the required recent rows per agent (equivalent observable results):
1. Replace the unbounded query with a window-function form supported by SQLite (e.g. `ROW_NUMBER() OVER (PARTITION BY agent_id ORDER BY created_at DESC)` filtered to `<= ?`) or another per-agent-limited strategy, passing `max_count` as a bound.
2. Keep the return shape/order identical to current behavior (each agent's list in chronological order, capped at `max_count`).
3. Verify with an observed/manual check (or existing tests if present) that agents with many past actions still yield the same recent slice as `get_recent_actions`/current output.

## Builder notes
(leave empty; builder fills in what it did + commit)
