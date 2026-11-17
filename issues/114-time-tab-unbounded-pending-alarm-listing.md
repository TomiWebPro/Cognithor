# [P2] `__time__` tab renders an unbounded pending-alarm list every turn

- Status: open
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

