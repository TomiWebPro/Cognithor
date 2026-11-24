# [P2] `reminder` reimplements the core `AlarmService` in raw SQL against `agent_alarms`

- Status: done
- Area: vision
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17b)
- App/core paths:
  - `apps/reminder/handler.py:187-191,208-212,229-233,246-273` (raw SQL set/list/cancel/check)
  - `core/time/alarm_service.py:43-99` (authoritative `set_alarm`/`check_alarms`)
  - `core/app/app_manager.py:91-99` (`AppHandlerContext` exposes only `get_app_config`)
  - `proposals/_lib-requests.md` section 2 (`apps._lib.schedule`, recurring-only)

## Problem

`reminder` bypasses the authoritative `AlarmService` and reimplements its
set/list/trigger/acknowledge logic with raw SQL on the core-owned `agent_alarms`
table, reached only through the private handle `ctx._agent_app_mgr._svc`. The
source comments admit the duplication:

```python
# apps/reminder/handler.py:187-191,257
svc.execute(
    "INSERT INTO agent_alarms (id, agent_id, alarm_time, time_type, message, "
    "triggered, created_at) VALUES (?, ?, ?, 'agent', ?, 0, ?)",
    (alarm_id, agent_id, _fmt(due), _REMINDER_TAG + text, now.isoformat()),
)
...
svc.execute("UPDATE agent_alarms SET triggered = 1 WHERE id = ?", (r["id"],))
```

Concrete divergences from `core/time/alarm_service.py:43-99`: core stamps
`created_at` with real UTC, the app uses agent time; core `check_alarms` has no
`LIMIT` and no message-tag filter, the app adds both; and the app maintains a
parallel observability path (its own `check` op) separate from the canonical
alarm banner the simulator is supposed to render. Any core schema/trigger
change silently desyncs the app.

`AppHandlerContext` (`core/app/app_manager.py:91-99`) exposes only
`get_app_config`, so the app is forced into private `svc` access. The accepted
`apps._lib.schedule` request covers *recurring* alarms only, not this one-shot
path.

## Why it matters (vision link)

VISION.md:12-15 requires extension-only growth with `core/` frozen; VISION.md:35
flags "anything a human can't observe via the simulator." Here core alarm logic
is duplicated *into* an app via raw SQL on a core table, so reminders are visible
to a human only through this app's private tab view rather than the canonical
alarm path (cf. #116). The drift is silent and grows with core changes.

## Suggested fix

Core change unavoidable for a clean fix: gate adds a controlled
`AppHandlerContext` API (e.g. `set_alarm`/`list_alarms`/`check_due_alarms`
delegating to `AlarmService`) — or extends the `apps._lib.schedule` request to
cover one-shot alarms — then `reminder` delegates to it and drops its private
`svc` access and raw SQL. Keep the app's result shape (due tab, `fired=1`
observation) unchanged. Observe one smoke in `python main.py -s` that a reminder
set/fires/acknowledges identically before and after.

## Builder notes
Fixed on `build/test` (commit subject: `fix: 123-reminder-delegate-to-core-alarm-api`).

Added the controlled alarm/clock API the issue asks for to
`AppHandlerContext` (`core/app/app_manager.py`): `agent_now()`,
`set_alarm()`, `list_alarms()`, `get_pending_alarms()`,
`get_triggered_alarms()`, `check_due_alarms()` and `cancel_alarm()`. All
delegates build the authoritative `TimeService` / `AlarmService` from the
agent-scoped DB handle **inside core**, so the private `_agent_app_mgr._svc`
handle no longer escapes to any app. Services are built fresh per call because
`TimeService` caches its config at construction while harnesses advance agent
time via `TimeService.set_config` — a cached instance would go stale.

`apps/reminder/handler.py` now routes set/list/cancel/check through those
accessors. The raw-SQL `agent_alarms` INSERT/SELECT/UPDATE/DELETE, the
hand-rolled `_agent_now()` mirror of `TimeService.now()`, the uuid-based id
generation and every private-`svc` read are deleted. Reminder-owned filtering
(message tag) stays in the app; result shapes are unchanged (`alarm_id`,
`message`, `due_at`, `seconds_until`, `agent_time`, `fired`, `fired_count`,
`next_in_seconds`, `_wait_seconds`, `_open_tabs`). Core now owns `created_at`
(real UTC) and `check_alarms` firing semantics, so the divergence called out in
the issue is gone. No `apps/_lib/` edit was made; `api_service/`, `endpoint/`,
`README.md`, `BATCH-QUEUE.md` and `queues/` were not touched. Per the run's
hard rule, `core/` was edited only in the same run as this Status flip.

Verification: `python3 tests/sim_observe.py` exit 0 with `OBSERVE SESSION
COMPLETE` (full output read; reminder observed
`open=opened set=True ... fired=1 wait_hint=None`, identical to baseline apart
from random ids/timestamps). `python3 -m pytest
tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q` →
21 passed, no new failures; adding `tests/test_apps_reminder.py` → 24 passed.
