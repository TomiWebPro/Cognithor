# [P2] AlarmScheduler wakes idle agents by mutating `agent.status` outside tabs — the simulator cannot drive or observe it

- Status: done
- Area: vision
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `core/time/scheduler.py:68-102` — `_tick()` fires due alarms; at `:97-98` it flips a persisted agent field: `if agent.status == "idle": update_agent(agent_id, status="active")`.
  - `agents_service/database.py:77`, `:116`, `:155-172`, `:226` — `status` is authoritative, persisted agent state (default `"active"`), mutable via `update_agent`.
  - `core/agent/runner.py:109-110` — production gates only on `"paused"`; nothing in the turn loop reads, renders, or records `idle`.
  - `sim_agent_service/simulator.py:151-152` (scheduler started), `:380-500`, `:1117-1183` — no status read, no command to set `idle`, no wake line in any emitted context.
  - Contrast: #133 (done) is about `cron_job`'s *private* scheduler clone, not core's own status transition; #225 is the `paused` gate; #214 is cross-agent API access. None names the idle→active wake as simulator-invisible state outside tabs.

## Problem

At `core/time/scheduler.py:97-98`, firing an alarm for an idle agent silently changes an authoritative field via `update_agent(agent_id, status="active")`. There is no tab update, no past-action row, no command surface, and no line in any rebuilt context. The state change is real and persisted, but it happens outside the one place the harness treats as the agent's world.

A human rehearsing with `python -m cli_service.server -s` cannot put an agent into `idle` (no command exists), cannot see the transition when an alarm fires, and cannot step through the behavior change that follows. The only places that currently set `idle` are tests (`tests/test_core_alarm_progression.py:87`, `tests/test_core_alarm_scheduler_lifecycle_smoke.py:82`, …), so the one actor the simulator represents can never reach this state at all.

## Why it matters (vision link)

VISION.md:35-36 — "anything a human can't observe via the simulator" is a vision break. agent.md rule 1 — "State is tabs, not transcript"; an authoritative behavior switch that never reaches a tab violates that model. VISION.md:22-23 — every agent behavior must be human-drivable through the simulator.

## Suggested fix

Prefer a tab-shaped fix: when the scheduler wakes an agent, emit a bounded, canonical line into the agent's context (e.g. in `__time__`) and a compact past-action row through the same shared path in both runner and simulator, so the wake is visible in the rebuilt world. Alternatively, add an `idle`/`wake` command pair to both `AgentRunner` and simulator `_dispatch` so a human can reproduce the transition. Any core change should stay in `core/time/scheduler.py` plus the shared renderer; do not add app-owned scheduler state (that would repeat #133). Verify by observing a simulated idle → alarm fires → wake sequence in `tests/sim_observe.py`.

## Builder notes
Batch-G (2fd2b86, merged 7fe86bc): fix + flipped/passing baseline or new regression test; targeted 74 passed + sim_observe green.

