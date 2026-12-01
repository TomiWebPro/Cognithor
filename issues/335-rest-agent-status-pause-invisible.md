# [P1] `PUT /agents/{id}` `status` freezes an agent's whole world with no tab, cause line or replayable command

- Status: done
- Area: vision
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `api_service/routers/agents_router.py:259-269` — `status = payload.get("status")` passed to `agent_mgr.update_agent(...)`
  - `agents_service/database.py:155,172,181,226` — `status` is a persisted, authoritative agent field
  - `core/agent/runner.py:109-110` — `if getattr(agent, "status", "active") == "paused": raise ValueError(...)` (the whole turn is refused)
  - `grep -rn "record_action" api_service/` returns zero; `grep -rn "paused\|set_status" sim_agent_service/` returns zero

## Problem

An authenticated operator can freeze an agent with one REST call:

```python
# api_service/routers/agents_router.py:259-269
status = payload.get("status")
record = agent_mgr.update_agent(
    agent_id=agent_id, ..., status=status,
)
```

`status` is authoritative: `AgentRunner.run_turn` refuses the **entire** turn when it is `paused` (`runner.py:109-110`), so no context is built, no tab is opened, and no past action is recorded. Yet no tab represents `status`, no `__past_actions__` row explains the freeze, and there is no brace/simulator command a human could issue to reproduce or undo it. A human rehearsing in `python -m cli_service.server -s` sees a fully working agent, so the rehearsed world and the frozen production world diverge completely with no observable cause. (Per open #214, any JWT holder can reach this route, widening exposure beyond an operator.)

Not already filed: #225 (open) is a **drift** finding scoped to the simulator's missing *gate* — it never names a REST write as the mutation source. #276 (open) names the **AlarmScheduler** as the source of out-of-tab `status` mutation. #332 (open) concerns `PATCH /tabs/{tab_id}/persist` on `apps_router` and tab *shape*, a different route and state field. No issue names `PUT /agents/{id}` `status` as an invisible operator-controlled freeze with no cause line or replayable command.

## Why it matters (vision link)

`VISION.md:22-23` — "a human must always be able to step into the agent's shoes." `VISION.md:35-36` — "vision breaks: anything a human can't observe via the simulator" is explicitly the auditor's lens. `VISION.md:4-5` — the agent's world is rebuilt from tabs every turn; a REST-only mutation that reduces that world to nothing, with no cause line and no command to reproduce it, makes the human's observed world incomplete and unreproducible.

## Suggested fix

Frozen-`api_service` exception (as used by #310/#319/#320/#332), one session:

1. In `agents_router.update_agent`, when `status` actually changes, emit one compact, bounded past-action row via the shared writer (`app.state.past_actions_svc` in `api_service/main.py`), mirroring the payload shape at `core/agent/runner.py:260-272` — record only `{status: value}`, never any rendered content.
2. Add a `set_status` command (`active`/`paused`) to `AgentRunner` and to `simulator._dispatch` so a human can drive the transition in the simulator, with result shapes matching the other control commands.
3. Surface the agent's `status` in a canonical system line in the rebuilt context so the refusal is explained when paused.
4. Verify by observation: pause an agent via REST, open the simulator, read `__past_actions__` and the canonical status line in the rebuilt context, and confirm one cause line explains the freeze and the same command reproduces it. Run `tests/sim_observe.py` and the paused-agent smoke tests, and read the full output.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.
