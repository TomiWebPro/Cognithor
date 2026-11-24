# [P2] `__time__` tab renders an unbounded pending-alarm list every turn

- Status: done
- Area: waste
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17)
- App/core paths:
  - `core/time/time_handler.py:76-83` — renders every pending alarm with no count cap (`for a in pending`, full `message`)
  - `core/time/alarm_service.py:128-144` — `get_pending_alarms` has `SELECT ... WHERE triggered = 0` with no `LIMIT`; `set_alarm` (`:43-76`) caps neither alarm count nor `message` length
  - `core/app/app_manager.py:652-653,681-688` — time-tab text included in the no-budget per-turn context assembly

## Problem

Both the number of pending alarms and each alarm's `message` are unbounded. The always-on `__time__` tab emits one full line per pending alarm on every context rebuild, so an agent that accumulates alarms (or sets a long message) pays a growing block every turn. Distinct from #076 (runner re-injects *triggered* `[Alarm Ringing!]` banners) — this targets the *pending/future* alarm list in the time tab — and from #043 (static command help only).

## Why it matters (vision link)

VISION.md:24-25 "every wasted token … is paid on EVERY turn. Bloat is the enemy"; VISION.md:33 "Waste: … untruncated listings." The `__time__` tab is persistent, so growth is continuous.

## Suggested fix

Core system handler change. In `TimeHandler.generate_interface` (`core/time/time_handler.py:76-83`), cap the list (e.g. `pending[:10]` with a `... (N more pending alarms)` marker) and truncate each `msg` to a short budget; bound `get_pending_alarms` with a `LIMIT` (or slice in the handler) so the full row set is not materialized each render. Keep alarm persistence/acknowledgement semantics unchanged.

## Builder notes

Fixed on `build/test`, commit `fix: 114-time-tab-unbounded-pending-alarm-listing`.

- `core/time/time_handler.py`: added `_PENDING_ALARM_CAP = 10` and
  `_PENDING_MSG_CAP = 80`. `generate_interface` now fetches at most 10
  pending alarms, truncates each message to 80 chars + `…`, and appends an
  exact `... (N more pending alarms)` marker using a cheap COUNT.
- `core/time/alarm_service.py`: `get_pending_alarms(agent_id, limit=None)`
  gains an optional `LIMIT` (default `None` keeps every existing caller/test
  unchanged) and a new `count_pending_alarms()` for the exact hidden count.
- Alarm persistence, triggering and acknowledgement semantics untouched.

Observe probe: 15 pending alarms with 120-char messages rendered 10 rows,
`... (5 more pending alarms)`, and no message longer than 80 chars. Verified
`python3 tests/sim_observe.py` exit 0 and `python3 -m pytest
tests/test_apps_file_search.py -q` 3 passed (same as baseline); full time/alarm
context smokes also pass. No `apps/_lib/` edit; no helper request needed
(core-layer local caps only). No core capability change — pure display budget.

