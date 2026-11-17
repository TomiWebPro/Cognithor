# [P1] Simulator `wait`/`wait_until` branches omit post-command context refresh (inconsistent command loop behavior)

- Status: open
- Area: drift
- Found: 2026-11-16 by cognithor-audit (run #manual)
- App/core paths:
  - `sim_agent_service/simulator.py:764-777` (`wait` command branch: appends result and records past action, but does not append refreshed `context`)
  - `sim_agent_service/simulator.py:778-818` (`wait_until` command branch: appends error/result payload and records past action, but does not append refreshed `context`)
  - `sim_agent_service/simulator.py` other state/command branches (e.g. `open`, `close`, `execute`, `config`, notes/diary/alarm handlers) append `{"type":"context","content":_ctx()}` after applying effects/results

## Problem
In `_dispatch`, most commands that complete an action append a refreshed context snapshot so the caller immediately sees the updated world state. The `wait` and `wait_until` branches do not:

```python
# sim_agent_service/simulator.py (wait)
result = {"status": "finished_waiting", "duration_seconds": duration}
results.append({"type": "result", "command": "wait", "data": result})
if past_actions_svc:
    past_actions_svc.record_action(agent_id, "assistant", json.dumps(result), time_svc=time_svc)
# no results.append({"type":"context", "content": _ctx()})

# sim_agent_service/simulator.py (wait_until)
...
results.append({"type": "result", "command": "wait_until", "data": payload})
if past_actions_svc and payload is not None:
    past_actions_svc.record_action(agent_id, "assistant", json.dumps(payload), time_svc=time_svc)
# no refreshed context appended
```

This makes wait command responses structurally different from other simulator command responses in the same session/protocol, even though time/alarms/state may have progressed and the agent/human benefits from seeing the post-wait context.

## Why it matters (vision link)
`agent.md` Testing rules: "The simulator is the contract" and "Every app human-drivable through the simulator... a human must always be able to step into the agent's shoes." Consistent, observable turn outputs (including updated context after command effects) are required for reliable human-in-the-loop simulation and for parity of behavior expectations with production command handling.

## Suggested fix
In one session, make simulator wait handling consistent with other command branches:
1. After appending `wait`/`wait_until` results (both success and error paths where appropriate), append a refreshed context (`{"type":"context","content":_ctx()}`) so observers see current state/time/tab updates.
2. Keep payload shapes, past-action recording, and wait semantics unchanged; only adjust output sequencing/consistency.
3. Observe in `python main.py -s` that `wait` and `wait_until` now return a context snapshot like other commands and that behavior remains coherent.

## Builder notes
(leave empty; builder fills in what it did + commit)
