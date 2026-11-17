# [P2] `reminder` reimplements the core `AlarmService` in raw SQL against `agent_alarms`

- Status: open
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
(leave empty; builder fills in what it did + commit)
