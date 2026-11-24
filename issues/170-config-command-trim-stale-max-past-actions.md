# [P1] `config max_past_actions` trims with the stale pre-config limit in production, deleting history the simulator keeps

- Status: done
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
Fix-dept run on `build/test` (synced with `origin/main`, no conflict). All 13
issues in the assigned candidate list (015, 023, 030, 046, 051, 053, 056, 059,
061, 065, 086, 090, 096) were already `done` from earlier runs, so this run took
the oldest genuinely open P1 drift issue in `issues/` (#170). No dept-owned app
dir was touched (change is core-local), and no other run's work was duplicated.

What changed:
- `core/agent/runner.py`: after `_handle_commands_in_order()` returns, recompute
  the local `max_pa` from the now-authoritative `agent.max_past_actions` via the
  shared `clamp_max_past_actions()` helper, before `trim_actions()`. A
  `config max_past_actions` command could update the agent mid-turn while the
  pre-LLM `max_pa` stayed stale, so production physically deleted history the
  simulator keeps (the simulator refreshes its own limit in the config branch).
  The same refreshed value now drives the end-of-turn rebuilt/saved context;
  dropped the redundant `final_max_pa` recomputation. No app, `apps/_lib/`,
  README.md, BATCH-QUEUE.md or `queues/` edit.

Verification (observe, don't assert):
- Direct two-path observation (`/tmp/opencode/obs_170.py`, temp DBs): agent with
  `max_past_actions=3` + 10 seeded past actions, one `config max_past_actions=10`
  turn. Simulator: `rows=10`, `agent.max_past_actions=10`; production runner:
  `rows=10`, `agent.max_past_actions=10` (before the fix the runner trimmed to
  3). Both paths preserve the raised-limit history.
- `python3 tests/sim_observe.py` -> EXIT=0, 543 `###` sections read including
  open→execute→READ, write→read roundtrip, file_watch diff and
  `OBSERVE SESSION COMPLETE` — no exceptions.
- `python3 -m pytest tests/test_apps_file_search.py -q` -> 3 passed; no new
  failures vs baseline (known baseline failure: `test_open_execute_and_matches`
  open-interface expectation).

Code fix commit: `e9def93` — `fix: 170-config-command-trim-stale-max-past-actions`.

