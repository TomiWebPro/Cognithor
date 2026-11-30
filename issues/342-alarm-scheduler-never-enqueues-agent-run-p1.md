# [P1] `AlarmScheduler` never enqueues or invokes an agent run

- Status: open
- Area: vision
- Found: 2026-11-25 by manual project audit
- App/core paths:
  - `core/time/scheduler.py:68-102` — fires alarms and may change `idle` to `active`
  - `api_service/main.py:88-93` — starts the scheduler but supplies no runner/worker callback
  - `core/agent/runner.py:95-274` — only entrypoint to model execution
  - `core/time/scheduler.py:25-26` — assumes the runner will pick up alarms on some future `run()` call

## Problem

When an alarm becomes due, the daemon marks it triggered and may flip the agent status. It never creates a run, enqueues work, or invokes `AgentRunner`. Because no other production component invokes the runner either, scheduled reminders and cron-style routines cannot actually wake an agent into action.

## Why it matters (vision link)

`VISION.md:7,19-21` treats simulated time, alarms, and scheduled routines as agent cognition. A scheduler that only mutates DB flags does not deliver scheduled agency, and the frontend cannot observe a run starting from an alarm.

## Suggested fix

1. Add a durable run queue/outbox keyed by `agent_id`, `trigger_id`, and scheduled time.
2. Have `AlarmScheduler` enqueue an idempotent wake run after a successful alarm transition.
3. Add a worker that consumes queued runs through the same production runner used by the API.
4. Preserve alarm notification semantics fixed by #301 and make the wake observable through the event stream.
5. Test: due alarm -> one queued run -> runner sees alarm -> completion -> duplicate scheduler ticks do not enqueue duplicates.

Non-duplication: #276 owns the invisible idle->active status mutation; #301 owns the ringing-banner race. Neither causes an agent run.

## Builder notes
