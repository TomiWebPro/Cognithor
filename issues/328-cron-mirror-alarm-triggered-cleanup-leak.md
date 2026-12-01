# [P2] cron_job re-arm cannot remove a triggered mirror alarm, leaking phantom rows into the alarm tab

- Status: done
- Area: vision
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `apps/cron_job/handler.py:94-97` — `_drop_mirror_alarm` calls `ctx.cancel_alarm(str(alarm_id), agent_id)` and ignores the return value
  - `apps/cron_job/handler.py:168` — `_cancel_job` cleanup path; `:193-194` — `_check_jobs` re-arm drops the old mirror then creates a new one
  - `core/time/alarm_service.py:273-294` — `cancel_alarm` existence check and DELETE are both gated on `triggered = 0` (`:276`, `:282`)
  - `core/time/alarm_service.py:153-172` — `acknowledge_alarm` deletes by id *without* the `triggered = 0` guard (the accessor that could clean this up)
  - `core/time/alarm_service.py:40-47` — `build_alarm_notification` `previous` branch renders stale alarm IDs into every rebuilt context
  - `core/time/alarm_service.py:174-190` — `get_triggered_alarms` returns every triggered row with no bound
  - `core/time/scheduler.py:71-88` — 1 s daemon flips `agent_alarms.triggered = 1`
  - `core/app/app_manager.py:363-393` — `AppHandlerContext` exposes `set_alarm` / `check_due_alarms` / `cancel_alarm` but **no** `acknowledge_alarm` delegate

## Problem

`cron_job` mirrors each job's `next_run` into a core `[cron:<id>]` alarm so it appears in `__time__` and can wake an idle agent (the #133 fix). When that alarm comes due, the 1 s `AlarmScheduler` flips its row to `triggered = 1`. On the next `cron_job check`, re-arm tries to remove the old mirror before creating a new one:

```python
# apps/cron_job/handler.py:94-97
def _drop_mirror_alarm(ctx, agent_id, job):
    alarm_id = job.get("alarm_id")
    if alarm_id:
        ctx.cancel_alarm(str(alarm_id), agent_id)   # return value ignored

# apps/cron_job/handler.py:193-194  (inside _check_jobs, per due job)
_drop_mirror_alarm(ctx, agent_id, job)
job["alarm_id"] = _mirror_alarm(ctx, agent_id, job, new_next)
```

But `AlarmService.cancel_alarm` only matches rows with `triggered = 0`:

```python
# core/time/alarm_service.py:282
"SELECT id FROM agent_alarms WHERE id = ? AND agent_id = ? AND triggered = 0"
```

For an already-fired mirror this returns `None` → `False`, so the row is **never deleted**. The app ignores the `False`, creates a fresh mirror, and stores the new id. Each fire therefore leaves one dead `[cron:<id>]` row behind. Because `get_triggered_alarms()` (`:174-190`) is unbounded, these accumulate: every rebuilt context keeps emitting the compact reminder (`[Alarms awaiting acknowledgement: <cron id>, ...]` at `:40-47`) for alarms whose jobs have already fired and been re-armed, and the fetched row set grows without limit. The app cannot fix this itself: `AppHandlerContext` has no `acknowledge_alarm` delegate (`:363-393`), and `acknowledge_alarm` — which deletes by id without the `triggered` guard — is the only core accessor that would work.

This is distinct from open #301 (the scheduler consuming the `triggered` transition so the full `[Alarm Ringing!]` banner never renders — a delivery problem), #215 (the *cost* of the unbounded triggered fetch, not its producer), #248 (stale banner after an in-turn `acknowledge_alarm` command), #324 (`reminder.check` firing other agents' alarms), and done #133 (which introduced the mirror but could not address cleanup because of this very guard). None identifies the cron re-arm's silent cleanup failure as the source of the phantom rows.

## Why it matters (vision link)

VISION.md:35-36 — "vision breaks: anything a human can't observe via the simulator." The clock transition that creates these rows is owned by a background daemon writing directly to the frozen `agent_alarms` table (`core/time/scheduler.py:71-88`); a human rehearsing in the simulator sees a permanent "awaiting acknowledgement" line for a job that already fired, and the true job state (fired → re-armed) is never reflected. VISION.md:3-4 / agent.md:20 — "the world is its open tabs," yet the tab-world reports alarms that no longer exist. VISION.md:12-15 — the app's cleanup shape is forced by a gap in frozen core's app-facing API. VISION.md:33 — unbounded per-turn context bloat compounds the leak.

## Suggested fix

App-shaped where possible, with one small, unavoidable core addition:

1. Add `acknowledge_alarm(alarm_id, agent_id)` to `AppHandlerContext` (`core/app/app_manager.py:363-393`), delegating to `AlarmService.acknowledge_alarm` (`core/time/alarm_service.py:153-172`), which deletes by id and is already owner-scoped. No new SQL.
2. Change `_drop_mirror_alarm` (`apps/cron_job/handler.py:94-97`) to use `ctx.acknowledge_alarm` so a fired mirror is removed regardless of `triggered`, and check the result in `_cancel_job` / `_check_jobs`. Keep the `[cron:<id>]` tag and all result shapes unchanged.
3. Verify by observation (agent.md rule #1, `tests/sim_observe.py`): create a 1-second cron job, let a scheduler tick pass, run `cron_job check` twice, then read several rebuilt contexts — no stale `[cron:<id>]` remains in the "awaiting acknowledgement" line and `get_triggered_alarms()` count stops growing. Keep runner and simulator identical (both funnel through `AppTabManager.process_tab_operations`).

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.

