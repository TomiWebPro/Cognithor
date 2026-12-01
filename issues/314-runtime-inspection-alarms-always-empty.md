# [P2] Runtime-inspection endpoints always report zero alarms (wrong `app.state` attribute)

- Status: done
- Area: vision
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `api_service/main.py:87` — registers the service as `app.state.alarm_svc = AlarmService(...)`
  - `api_service/routers/agents_router.py:39` — `list_agents_runtime` reads `getattr(request.app.state, "alarm_service", None)` (wrong name)
  - `api_service/routers/agents_router.py:46`, `:72-74` — the resulting `batch_alarms = {}` makes every agent render `"alarms": []`, `"alarms_count": 0`
  - `api_service/routers/agents_router.py:156-163` — `_build_runtime` (`GET /agents/{agent_id}/runtime`) repeats the same wrong lookup and always takes the empty-alarms branch
  - `api_service/routers/alarms_router.py:13-14`, `:24-31` — the correct attribute (`app.state.alarm_svc`) used by the dedicated alarms endpoint, which *does* list the alarms
  - `core/time/time_handler.py:69-76` and `sim_agent_service/simulator.py:300-307`, `:406` — the same alarms are visible in the agent's `__time__` tab and in the simulator's context

## Problem

The two operator-facing "runtime" inspection endpoints look up a service under an
attribute name that is never registered:

```python
# api_service/routers/agents_router.py:39 and :156
alarm_svc = getattr(request.app.state, "alarm_service", None) if request else None
```

`api_service/main.py:87` stores the service as `alarm_svc`, not `alarm_service`, so
this `getattr` always returns `None` (the default). Consequences:

- `GET /agents/runtime`: `batch_alarms = {}` at `agents_router.py:46`, so every
  entry returns `"alarms": []` and `"alarms_count": 0` (`:72-74`) regardless of
  how many alarms exist.
- `GET /agents/{agent_id}/runtime`: `alarm_svc is None` at `:157`, so the `else`
  branch at `:161-163` always reports empty alarm state.

This is a silent false negative: `GET /agents/{agent_id}/alarms` (the dedicated
endpoint, which uses the correct `app.state.alarm_svc`) lists the very alarms the
runtime endpoints claim do not exist. A human inspecting an agent through the
runtime view therefore sees a different world than the agent sees in its
`__time__` tab and than the simulator shows.

## Why it matters (vision link)

VISION.md:22-23: "Every app human-drivable through the simulator … a human must
always be able to step into the agent's shoes." The runtime-inspection endpoints
are part of that human observability surface. Reporting zero alarms when alarms
are active breaks the single-source-of-truth principle (agent.md testing rule
#1: observe what the agent actually sees) and sends an operator diagnosing a
"silent agent" down the wrong path.

## Suggested fix

API-local, one session, no new capability and no `core/` change:

1. In `api_service/routers/agents_router.py`, change both lookups (`:39` and
   `:156`) from `getattr(request.app.state, "alarm_service", None)` to
   `getattr(request.app.state, "alarm_svc", None)` — the same attribute
   `alarms_router.py:14` already uses.
2. Verify by observation (agent.md rule #1), not by wording assertion: create an
   alarm via `POST /agents/{id}/alarms`, then READ `GET /agents/runtime` and
   `GET /agents/{id}/runtime` and confirm `alarms` / `alarms_count` match
   `GET /agents/{id}/alarms` both before and after acknowledgement.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.

