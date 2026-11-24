# [P1] Every turn loads every triggered alarm from the DB just to render three IDs

- Status: open
- Area: waste
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `core/time/alarm_service.py:51-67` — `collect_alarm_notification`, called on every turn; `:64` calls `get_triggered_alarms` with no limit
  - `core/time/alarm_service.py:174-190` — `get_triggered_alarms`: `SELECT * ... WHERE agent_id = ? AND triggered = 1` with **no `LIMIT`**, building a full dict (including the up-to-500-char `message`) per row
  - `core/time/alarm_service.py:40-47` — the `previous` branch uses only `ids[:3]` plus a `+N more` count
  - `core/agent/runner.py:117` and `sim_agent_service/simulator.py:404` — both dispatch paths call the collector every turn
  - Contrast `core/time/alarm_service.py:192-200` + `core/time/time_handler.py:75-85` — the pending-alarm path was bounded by #114 with `count_pending_alarms` + a 10-row limit

## Problem

The compact "awaiting acknowledgement" reminder is built from a full, unbounded table read on the critical path of every turn:

```python
# core/time/alarm_service.py:61-67
fresh = alarm_svc.check_alarms(agent_id)
fresh_ids = {a["id"] for a in fresh}
previous = [
    a for a in alarm_svc.get_triggered_alarms(agent_id)   # SELECT * no LIMIT
    if a["id"] not in fresh_ids
]
return build_alarm_notification(fresh, previous)

# :40-47 — only the IDs are ever used
ids = [a["id"] for a in previous]
shown = ", ".join(ids[:3])
more = f" (+{len(ids) - 3} more)" if len(ids) > 3 else ""
```

With N triggered-but-unacknowledged alarms, N complete rows (id, times, `message`) are fetched and turned into dicts each turn, then all but three IDs are discarded. Measured shape: ~300-500 chars/row → ~150 KB of allocation per turn at N=300, plus an unbounded SQLite result materialization. A model can create alarms cheaply (`set_alarm`), so N grows within a session.

The sibling *pending* list was explicitly bounded by done #114 for exactly this "rendered every turn" reason; the triggered/reminder path was left unbounded. Open #204 covers the **fresh burst** banner's uncapped lines on the turn alarms fire; this is the **subsequent-turn reminder** query, a different surface. No open issue covers it.

## Why it matters (vision link)

VISION.md:24-25 — "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." VISION.md:33 — "Waste: ... untruncated listings, duplicate context." The alarm collector runs inside both `AgentRunner.run()` and simulator `_dispatch` before the prompt is assembled, so an unbounded DB read and N dict allocations are paid on every turn even though only three IDs are rendered. VISION.md:22-23 additionally requires a responsive, observable simulator rehearsal.

## Suggested fix

Core edit is unavoidable — this is a built-in harness tier shared by both dispatch paths, and capping at either caller would reintroduce the drift agent.md:38-42 forbids. Keep it small and session-bounded:

1. Add to `AlarmService` (`core/time/alarm_service.py`) a bounded query for this display path, e.g. `get_triggered_alarm_ids(agent_id, limit=3, exclude_ids=()) -> list[str]` using `SELECT id ... WHERE agent_id = ? AND triggered = 1 AND id NOT IN (...) ORDER BY alarm_time ASC LIMIT ?`, plus a `count_triggered_alarms(agent_id, exclude_ids=())` for the `+N more` figure. Apply the `LIMIT` in SQL, not by slicing in Python. Note the exclusion must happen **before** the limit so freshly-fired alarms do not consume the three slots.
2. Change `build_alarm_notification`'s `previous` argument to that bounded ID list plus a count (it reads only `a["id"]` today), and route `collect_alarm_notification` (`:63-67`) through the new helpers. Leave the `fresh` banner branch and `check_alarms` unchanged so #204/#076/#116 behavior is identical.
3. Verify by observation (agent.md rule #1): in `python -m cli_service.server -s`, set >3 alarms, advance the clock past them, submit a plain turn, and read the rebuilt context — the compact reminder shows three IDs and a correct `+N more`, the fresh banner still shows the messages, and the collector's query returns at most three rows. Keep runner and simulator byte-identical in shape.

## Builder notes

