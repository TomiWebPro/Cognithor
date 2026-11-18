# [P1] `AlarmService.acknowledge_alarm` / `cancel_alarm` are keyed by bare `alarm_id` (cross-agent alarm deletion)

- Status: done
- Area: security
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18-v2)
- App/core paths:
  - `core/time/alarm_service.py:101-108` (`acknowledge_alarm`)
  - `core/time/alarm_service.py:187-195` (`cancel_alarm`)
  - `core/time/alarm_service.py:17-19` (`_generate_alarm_id` uses `random.choices`, not `secrets`)
  - `core/agent/runner.py:396-409` (`acknowledge_alarm` command passes model `alarm_id` straight through)
  - `api_service/routers/alarms_router.py:57-65` (`DELETE /alarms/{alarm_id}`)

## Problem
`agent_alarms` stores `agent_id` (`core/time/alarm_service.py:32`), but the two destructive accessors ignore it:

```python
# core/time/alarm_service.py:101-107
def acknowledge_alarm(self, alarm_id: str) -> bool:
    existing = self._svc.query_one(
        "SELECT id FROM agent_alarms WHERE id = ?", (alarm_id,))
    if existing is None:
        return False
    self._svc.execute("DELETE FROM agent_alarms WHERE id = ?", (alarm_id,))
```

`cancel_alarm` (`:187-195`) has the same shape. The `acknowledge_alarm` command takes `alarm_id` from model text in both dispatch paths (`core/agent/runner.py:397-402` and the simulator branch) and never scopes it to the acting agent, so agent A can acknowledge/cancel agent B's alarms by id. Ids are 8 chars from `random.choices` (`:17-19`, not a CSPRNG). The `DELETE /alarms/{alarm_id}` API route (`alarms_router.py:57-65`) has the same gap.

Existing issue #139 covers only a *non-string* `alarm_id` crash in this method; #017/#096/#116 concern alarm rendering/visibility. None adds owner scoping to `acknowledge_alarm`/`cancel_alarm`.

## Why it matters (vision link)
VISION.md: "Time is simulated (agent-own clock + alarms)" and "Time is cognition here" — alarms are a core cognitive/memory resource. Cross-agent deletion silently destroys another agent's scheduled wake-ups, breaking per-agent isolation and the human-observable alarm loop.

## Suggested fix
Core change unavoidable (frozen `core/`; gate owns it). Add `agent_id` to `acknowledge_alarm` and `cancel_alarm`, filter both the existence check and the `DELETE` by `agent_id`, and pass the trusted acting `agent_id` from the runner, simulator and alarms router. Return `False` / `{"error": "Alarm not found"}` for a foreign id so behavior is observable. Keep result shapes. Observe via `python main.py -s`: agent A cannot acknowledge agent B's alarm by id; an owned alarm still rings and acknowledges normally.

## Builder notes
Fixed in commit `fix: #145 ...` (core/time/alarm_service.py,
core/agent/runner.py, sim_agent_service/simulator.py,
api_service/routers/alarms_router.py). `acknowledge_alarm` and
`cancel_alarm` take an optional `agent_id` and scope both the existence
check and the `DELETE` with `AND agent_id = ?` when given; runner and
simulator pass the trusted acting `agent_id`, so a foreign id behaves
exactly like an unknown id (`False` / `{"error": "Alarm '<id>' not found"}`).
`DELETE /alarms/{alarm_id}` now requires an `agent_id` query param and
scopes the cancel to it (foreign id -> 404, message unchanged).
`_generate_alarm_id` uses `secrets.choice` instead of `random.choices`.
Result shapes unchanged.
Observed via simulator `_dispatch` (open/execute/context): B sets an alarm;
A acknowledging it returns "not found"; B acknowledging it returns
`acknowledged`; service-level `cancel_alarm` returns False for a foreign
agent and True for the owner, leaving zero residual alarms.
