# [P2] `cron_job` is a parallel scheduler with clock/state outside the tab model

- Status: open
- Area: vision
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `apps/cron_job/handler.py:37-39` (private `_svc` handle)
  - `apps/cron_job/handler.py:50-66` (own `app_cron_jobs` table)
  - `apps/cron_job/handler.py:69-81` (`_agent_now` mirrors `TimeService.now()`)
  - `apps/cron_job/handler.py:193-258` (reimplements fire/trigger/advance/wait)
  - `core/time/time_service.py:112-115`, `core/time/alarm_service.py:43-99`, `core/time/scheduler.py:16-102`

## Problem

`cron_job` is a second, parallel scheduler. It (a) re-derives the agent clock
by reading `time_config` in raw SQL instead of using `TimeService.now()`;
(b) owns a private `app_cron_jobs` table holding canonical job state
(`next_run`, `last_run`, `run_count`, `enabled`) reached only through the
private handle `ctx._agent_app_mgr._svc`; and (c) reimplements the
fire/trigger/advance logic of `AlarmService.check_alarms` + `AlarmScheduler`:

```python
# apps/cron_job/handler.py:37-39
def _get_svc(ctx):
    mgr = getattr(ctx, "_agent_app_mgr", None)
    return getattr(mgr, "_svc", None) if mgr is not None else None

# apps/cron_job/handler.py:69-70
def _agent_now(svc):
    """Mirror TimeService.now() from the time_config table (no core import)."""
```

It never calls `AlarmService.set_alarm` and is not driven by the 1s core
`AlarmScheduler` — jobs fire only when an agent turn happens to call
`execute {"action":"check"}`. Consequences a human cannot observe via
`python main.py -s`:
- Pending cron jobs and their schedule never appear in the canonical
  persistent `__time__` tab (`core/time/time_handler.py`), which renders only
  core alarms — the two notions of "scheduled time" silently disagree.
- Cron jobs cannot wake an idle agent the way core alarms do, so a recurring
  job can be missed entirely with no trace.
- Authoritative job state lives in a private table outside the tab model; the
  cron tab only echoes the last `execute` result, so a fresh tab reads "not
  executed yet" while the DB holds live jobs.

This is a different core-service reimplementation from #123 (which is only
`reminder` → `AlarmService`): here it is `TimeService` + the `AlarmScheduler`
recurring path in a separate app.

## Why it matters (vision link)

VISION.md:12-15 (extension-only growth, core frozen — a capability that must
reach into `_svc` and clone `TimeService`/the scheduler is not cleanly
extension-only) and VISION.md:35-36 + agent.md harness-diff rule 6 (state
outside tabs / non-authoritative state a human cannot observe via the
simulator).

## Suggested fix

Core change unavoidable for a clean fix: expose a controlled
`AppHandlerContext` clock/scheduling API so `cron_job` delegates to core
time/alarm services instead of raw SQL and the private handle. Note that
`proposals/_lib-requests.md:1074-1093` already requests `apps._lib.schedule`
(`agent_now` + a recurring-alarm API) — the new finding here is the vision
break (non-authoritative state and simulator-invisible firing), which those
helper requests do not address. Keep the `fired`/`_wait_seconds`/`Fired:` tab
result shape unchanged. Verify in `python main.py -s` that a cron job shows up
alongside core alarms and that its pending state is reflected in a tab a human
actually reads.

## Builder notes
(leave empty; builder fills in what it did + commit)
