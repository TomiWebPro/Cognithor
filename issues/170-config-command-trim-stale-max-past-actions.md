# [P1] `config max_past_actions` trims with the stale pre-config limit in production, deleting history the simulator keeps

- Status: open
- Area: drift
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `core/agent/runner.py:142` (captures `max_pa` before commands)
  - `core/agent/runner.py:376-377` (config command updates agent + `agent.max_past_actions` but not local `max_pa`)
  - `core/agent/runner.py:211` (trims with stale `max_pa`)
  - `core/agent/runner.py:223-228` (recomputes `final_max_pa` only for the saved context)
  - `sim_agent_service/simulator.py:330,604-607,920-921` (updates `max_pa = new_max` before trimming)
  - `core/past_action/past_actions.py:84-99` (`trim_actions` physically DELETEs rows)

## Problem
When an agent raises `max_past_actions` via a `config` command in the same
turn, the two dispatch paths trim stored past actions with different limits.
The simulator keeps its local limit in sync:

```python
# sim_agent_service/simulator.py:604-607
services["agent_mgr"].update_agent(agent_id, max_past_actions=new_max)
if agent is not None:
    agent.max_past_actions = new_max
max_pa = new_max                      # <-- updated
...
# :920-921
past_actions_svc.trim_actions(agent_id, max_pa)
```

The runner updates the agent but not its local `max_pa`:

```python
# core/agent/runner.py:142
max_pa = clamp_max_past_actions(agent.max_past_actions or 15)   # captured pre-command
...
# :376-377
self.agent_mgr.update_agent(agent.agent_id, max_past_actions=new_val)
agent.max_past_actions = new_val                                # local max_pa NOT updated
...
# :211
self.past_actions_svc.trim_actions(agent_id, max_pa)            # stale limit
...
# :223-224
final_max_pa = clamp_max_past_actions(agent.max_past_actions or 15)
final_ctx = self._build_agent_context(agent_id, agent, final_max_pa)
```

`trim_actions()` physically deletes rows
(`core/past_action/past_actions.py:84-99`), so the damage is irreversible. An
agent with `max_past_actions=3` and 10 stored actions that emits
`{"command":"config","max_past_actions":10}` keeps all 10 in the simulator,
but production deletes 7 — then builds the saved context with
`final_max_pa=10`, producing a context that advertises room for 10 actions
when only 3+the new rows remain. #085 only refreshed the *saved context* for
post-command mutations; #058 only bounded the config value; neither addressed
this trim-bound staleness.

## Why it matters (vision link)
agent.md Testing rules #3: "The simulator is the contract — `_dispatch` must
always accept exactly what production `AgentRunner` accepts … any drift breaks
a human's ability to step into the agent's shoes — treat that as a P0 bug."
VISION.md:22-23 requires every behavior to be human-drivable and observable
through the simulator. Here the same observed rehearsal preserves history
that production permanently destroys, so a human cannot trust the simulator
as a rehearsal of a `config` turn, and past actions silently diverge across
the two paths.

## Suggested fix
In `core/agent/runner.py`, after the config branch successfully updates
`max_past_actions` (`:376-377`), also refresh the local `max_pa` used by
`trim_actions` — e.g. set `max_pa = clamp_max_past_actions(new_val)` there, or
recompute `max_pa` from `agent.max_past_actions` immediately before the
`:211` trim (and drop the now-redundant `final_max_pa` recomputation at
`:223` if it becomes the same value). Cap the value with the same
`clamp_max_past_actions` helper the simulator uses at `:330` so the two limits
cannot diverge on a non-clamped new value. Verify through the simulator:
raise the limit in the same turn that history exceeds the old cap and confirm
row counts and the rebuilt `__past_actions__` content match production.
No app changes required; this is core-local parity plumbing.

## Builder notes

