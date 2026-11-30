# [P1] `AlarmScheduler` never enqueues or invokes an agent run

- Status: done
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

Fixed on `p1/alarm` (commit `44b0a2c`). No dept-owned app dirs, no
`apps/_lib/`, no README/BATCH-QUEUE edits.

Design: `api_service/alarm_wake.py` adds a **durable SQLite outbox**
(`agent_wake_runs`, same service DB as `agent_alarms`) with
`PRIMARY KEY (agent_id, alarm_id)`. `AlarmWakeQueue.enqueue` is one
`INSERT OR IGNORE` returning False on replay, so repeated `_tick`s, a second
scheduler, or an API restart cannot enqueue the same alarm twice. Rows left
`running` by a crash are reset to `pending` on startup (bounded by
`MAX_ATTEMPTS = 3`, afterwards `abandoned`) — documented at-least-once
delivery. A single `AlarmWakeWorker` (concurrency 1) atomically claims the
oldest pending row and runs it off-thread; `run_once()` is public for
deterministic tests.

Wiring: `AlarmScheduler.__init__` gained an optional `on_alarm` callback,
invoked after the existing trigger/idle-wake block and wrapped in try/except
so a queue failure cannot kill the loop or skip later alarms. `api_service/main.py`
lifespan uses `on_alarm=wake_queue.enqueue` (+ worker notify) and starts the
`AlarmWakeWorker`, stopping it on shutdown. No second runtime: the worker calls
`api_service/agent_runs.run_alarm_wake`, which uses `build_agent_runner` and
`run_loop` with small caps (`ALARM_WAKE_MAX_TURNS=3`, 60 s, 4096 tokens).
The wake prompt reuses `build_alarm_notification` (the #076/#301 banner
builder) so the model sees `[Alarm Ringing!] <message> (id=...)`; this is
prompt text only — alarm `triggered` state, the tab banner and #301 semantics
are untouched. The wake is also recorded as a user past action.

Soft outcomes are recorded, never crashed on: paused agent -> `skipped:
agent paused`; unknown agent -> `skipped: agent not found`; no active and no
registered provider (tracker probe) -> `skipped: no provider` before any
`chat` call. Worker-level exceptions are logged and stored as `failed`.

Tests: `tests/test_core_alarm_wake_run_fix.py` — 5 passed (due alarm -> exactly
one queued run -> runner prompt contains the ringing banner/message/id ->
completed; duplicate ticks + repeated enqueue dedupe; paused and absent agents
skip without a model call; no-provider soft skip with the scheduler still
firing later alarms; enqueue-callback and run failures are soft).
Regression: `python3 -m pytest -q tests/test_core_alarm*.py tests/test_api_alarm*.py`
-> 98 passed, 3 xfailed (pre-existing xfails); related
`tests/test_api_agent_run_endpoint_fix.py`, `tests/test_agents_runner_multi_turn_fix.py`,
`tests/test_api_runtime_alarm_state_always_empty_baseline.py` -> 15 passed.

Residual risk: outbox delivery is at-least-once per bounded attempt (a crash
mid-run may repeat one wake after restart, still capped at 3); one global
worker serialises wakes so a slow provider delays later alarms' wake runs
(they stay durably queued); provider detection is best-effort introspection
(custom gateways fall through to the worker's fail-soft path).
