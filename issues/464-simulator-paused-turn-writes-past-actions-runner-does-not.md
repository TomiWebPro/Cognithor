# [P1] Paused-turn refusal: simulator writes two past actions and trims history, production writes none

- Status: done
- Area: drift
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `sim_agent_service/simulator.py:424-435` — `_dispatch` paused branch, fresh status gate from `agent_mgr`
  - `sim_agent_service/simulator.py:432-434` — `record_action("user", raw)`, `record_action("assistant", json.dumps(err))`, `trim_actions(...)`
  - `core/agent/runner.py:121-126` — `run()` raises `paused_error(agent_id)` before any work
  - `core/agent/runner.py:198-212` — the only end-of-turn past-action recording block, unreachable on a paused turn
  - `core/agent/runner.py:232-241` — `except` re-raises without touching `past_actions_svc`
  - `core/agent/command_input.py:309, 319` — shared `is_paused()` / `paused_error()` used by both paths
  - `issues/225-paused-agent-simulator-executes-whole-turn-drift.md` (done) — the fix that introduced these simulator-only rows

## Problem

The paused gate is shared, but what happens *after* the gate is not:

```python
# sim_agent_service/simulator.py:428-435
if is_paused(turn_agent):
    err = error_result(paused_error(agent_id))
    results.append({"type": "error", "data": err})
    if past_actions_svc:
        past_actions_svc.record_action(agent_id, "user", raw, time_svc=time_svc)
        past_actions_svc.record_action(agent_id, "assistant", json.dumps(err), time_svc=time_svc)
        past_actions_svc.trim_actions(agent_id, max_pa)
    return results
```

```python
# core/agent/runner.py:121-126
agent = self.agent_mgr.get_agent(agent_id)
if agent is None:
    raise ValueError(f"Agent not found: {agent_id}")
if is_paused(agent):
    raise ValueError(paused_error(agent_id))     # <-- raises before :198-212, no history write
```

`run()` raises at `:126`, so the recording block at `:198-212` and the `finally` (`:242+`, which only records an endpoint *run* row) are never reached. The production agent's `__past_actions__` is byte-for-byte unchanged by a refused turn.

The simulator instead appends two rows — `YOU: <raw command>` and `HARNESS: {"error": "Agent … is paused — cannot execute"}` — and **physically trims** the agent's stored history to `max_pa`. A human rehearsing the same refusal (via `_dispatch` directly, or with an agent paused externally between simulator commands — the gate re-resolves persisted status from `agent_mgr` at `:424-425`) ends up with an explanatory trace and a destroyed tail that the deployed agent will never have. `_dispatch` is the contract per agent.md rule 3, so this is a real divergence even though `simulation_main` screens paused agents at selection (`:1153`, `:1173`).

## Why it matters (vision link)

agent.md:38-42, Testing rule 3 (binding): "`_dispatch` must always accept exactly what production `AgentRunner` accepts … Any drift breaks a human's ability to step into the agent's shoes — treat that as a P0 bug"; COORDINATION.md hard rule 3 repeats "simulator/runner drift = P0". VISION.md:32 makes drift a first-class lens and VISION.md:22-23 requires the human to be able to step into the agent's shoes. The two fabricated rows also get re-paid into the rebuilt context on every subsequent turn (VISION.md:24-25).

## Suggested fix

Simulator-side only, one session, no frozen-core change:

1. In the paused branch (`simulator.py:431-434`), delete the `record_action` calls and `trim_actions`, keeping only `results.append({"type": "error", "data": err})` and the early `return`. That makes the refused turn write zero history in both paths.
2. If a *persisted* cause line is actually wanted for a paused turn, do not add it simulator-only: add identical recording to both `run()`'s early-raise path and `_dispatch`, ideally through a shared helper in `core/agent/command_input.py`, and coordinate with open #335 (REST pause has no visible tab/cause line).
3. Observe, don't assert (agent.md rule #1): drive a paused agent through `tests/sim_observe.py`/`_dispatch` before and after, and READ `__past_actions__` in the rebuilt context — row count and tail must be unchanged by the refusal, matching `AgentRunner.run()` on the same agent. Leave the success path byte-identical.

Not a duplicate of done #225 (it filed the *missing gate*; its builder notes claim a "matching assistant past action" but never compared against `run()`'s zero writes — this is the residue that fix left behind), open #335 (REST pause visibility; proposes a new `set_status` command, says nothing about simulator history), open #363 (stale cached agent), open #276 (AlarmScheduler status mutation) or open #277 (user-role rows on *executed* commands). No open issue names the paused-turn branch's history writes.

## Builder notes
Batch-D (ba76b81/31af3cf, merged 2a99367): parity fix + flipped baseline or new batch-d regression test; 194+45 targeted green, sim_observe green.
