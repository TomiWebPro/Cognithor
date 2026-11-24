# [P2] Simulator omits the past-action record for set_alarm with missing time; runner records one

- Status: done
- Area: drift
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `sim_agent_service/simulator.py:746-767` — `if not alarm_time:` branch at `:754-756`; the `record_action` at `:765-766` and `_ctx()` at `:767` sit inside the `else:` at `:757`
  - `core/agent/runner.py:372-379` — `if not alarm_time:` branch calls `self._record_command_outcome(...)` at `:378` (no `consumed = True`)
  - `core/agent/runner.py:189-...` (`_record_command_outcome` emits an assistant past action)

## Problem
For `{"command":"set_alarm"}` with no/empty `time`, the two paths produce different `__past_actions__` history:

- Simulator (`simulator.py:754-756`): appends only an error result. Both `past_actions_svc.record_action(...)` (`:765-766`) and `results.append({"type":"context","content":_ctx()})` (`:767`) are nested under the `else:` at `:757`, so the missing-time path records **no** assistant past action and emits **no** context refresh.
- Runner (`runner.py:374-378`): logs a warning and calls `_record_command_outcome(agent_id, {"error": "time required for set_alarm"})`, which **does** record an assistant past action. `consumed` stays False, so the raw JSON block also remains in the response text.

Identical input therefore yields one extra past-action entry in production that is absent in the simulator contract. This is the inverse direction of most drift issues and was left behind by #042's fix: that builder note claims to have added the "time-required" record "matching simulator semantics," but the simulator actually omits it in this branch.

## Why it matters (vision link)
VISION.md:32 "Drift: simulator vs production `AgentRunner` accepting different things" and agent.md Testing rule 3 ("`_dispatch` must accept exactly what production `AgentRunner` accepts... treat that as a P0 bug"): the same agent command must produce the same observable `__past_actions__` in both paths or a human cannot step into the agent's shoes.

## Suggested fix
Pick one canonical behavior and apply it to both paths. Prefer recording the structured error past action in the simulator's `if not alarm_time:` branch (so the outcome is observable), and have both paths emit a refreshed context consistently. Do not re-introduce the #042 omissions for the success/past-time branches. Observe the same missing-time command in `python main.py -s` and in a scripted runner call and compare the `__past_actions__` tails.

## Builder notes
Fixed simulator-side only (frozen core untouched): added
`past_actions_svc.record_action(...)` to the `if not alarm_time:` branch of
`set_alarm`, recording the structured `{"error": "time required for set_alarm"}`
as an assistant past action — matching `AgentRunner._record_command_outcome`.
The raw JSON command remains unconsumed on both paths; no other branch changed.
Observed with a scripted `_dispatch`: `{"command":"set_alarm"}` followed by
`context` now shows both `YOU: {"command": "set_alarm"}` and
`HARNESS: {"error": "time required for set_alarm"}` in `__past_actions__`.
Commit: `fix: 155-set-alarm-missing-time-past-action-drift`.
