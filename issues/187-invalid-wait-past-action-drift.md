# [P2] Invalid `wait` records an assistant past action in the runner but not in the simulator

- Status: done
- Area: drift
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `core/agent/runner.py:555-579` — `wait` branch; the invalid-duration path at `:576-579` calls `_record_command_outcome(agent_id, {"error": "duration must be a positive number"})`
  - `sim_agent_service/simulator.py:916-930` — `wait` branch; `:922-924` only appends `{"type":"error"}`, and the `past_actions_svc.record_action(...)` at `:928-929` sits inside the successful `else:` at `:925`
  - `core/past_action/past_actions.py:192-204` — `summary`/`content` of each row is rendered into `__past_actions__` on every rebuilt turn
  - `issues/078-runner-wait-nonpositive-duration-drift-p1.md` — fixed the runner side only; its builder note claims parity for `duration=0/-1.5/missing/"abc"` without comparing persisted past actions
  - `issues/155-set-alarm-missing-time-past-action-drift.md` — the analogous divergence for `set_alarm`, fixed by aligning the simulator to the runner

## Problem

For `{"command":"wait","duration":0}` the two paths agree on the *in-turn*
error but disagree on the world they leave behind. The runner writes an
assistant error row into `__past_actions__`; the simulator writes none, so a
human rehearsing the same turn sees a different future context.

```python
# core/agent/runner.py:571-579 (invalid branch)
else:
    self._record_command_outcome(agent_id, {
        "error": "duration must be a positive number",
    })
    consumed = True
```

```python
# sim_agent_service/simulator.py:922-929 (invalid vs success branches)
if duration <= 0:
    err = {"error": "duration must be a positive number"}
    results.append({"type": "error", "data": err})     # no record_action here
else:
    result = {"status": "finished_waiting", ...}
    results.append({"type": "result", "command": "wait", "data": result})
    if past_actions_svc:
        past_actions_svc.record_action(agent_id, "assistant", json.dumps(result), time_svc=time_svc)
```

Observed on current `main` with a fresh temp service stack per path (dispatch
for the simulator; `AgentRunner._handle_commands_in_order` for production),
then reading the rebuilt `__past_actions__` tab:

```
SIM    past-action lines matching "duration must be a positive": []
RUNNER past-action lines matching "duration must be a positive":
  ['  [...] HARNESS: {"error": "duration must be a positive number"}']
```

This is the inverse direction of most drift findings and is the residual half
of #078: that fix added the runner record to match "simulator expectations"
but did not add the matching record to the simulator. It is distinct from #078
(which was about the runner consuming a zero/negative wait), #155 (`set_alarm`
missing time), #042 (the original config/alarm/wait recording sweep) and #178
(app-command summary labels).

## Why it matters (vision link)

agent.md Testing rule #3 (lines 38-42) is binding: "`_dispatch` must always
accept exactly what production `AgentRunner` accepts ... Any drift breaks a
human's ability to step into the agent's shoes — treat that as a P0 bug."
VISION.md:22-23 requires the human in the simulator to see what the agent sees,
and VISION.md:32 names simulator/runner drift directly. Past actions are
re-included in every subsequent turn, so the single missing row compounds
across the whole rehearsal.

## Suggested fix

Prefer the simulator-side, app-free fix used by #155 (the simulator is the
contract and `core/` is frozen):

1. In `sim_agent_service/simulator.py`'s `wait` branch, record the structured
   error for non-positive/invalid durations in `__past_actions__`
   (`past_actions_svc.record_action(agent_id, "assistant", json.dumps(err), time_svc=time_svc)`),
   matching `_record_command_outcome` in the runner. Leave the returned
   `{"type":"error"}` payload and the successful-wait row unchanged.
2. If the shared-outcome approach is preferred instead, define the wait-result
   payload once in `core/agent/command_input.py` and consume it from both paths
   in the same session — do not add a second label that only one path renders.
3. Observe with a fresh agent in `python -m cli_service.server -s`: send
   `{"command":"wait","duration":0}`, then `{"command":"context"}`; confirm the
   `HARNESS: {"error": "duration must be a positive number"}` line is present,
   and compare a scripted runner trace on a fresh agent so both tails match.
   Confirm a positive `wait` still produces only `finished_waiting`.

## Builder notes

Fixed locally on `build/test` (commit `fix: 187-invalid-wait-past-action-drift`)
with the no-core-change route, mirroring the #155 pattern. The simulator's
`wait` branch now calls `past_actions_svc.record_action(agent_id, "assistant",
json.dumps(err), time_svc=time_svc)` on the non-positive/invalid-duration path,
so it matches `AgentRunner._record_command_outcome`. The returned
`{"type":"error"}` payload and the successful-wait `finished_waiting` row are
unchanged; no shared helper is needed, so no `_lib` request was filed.

Added a #187 observation block to `tests/sim_observe.py`: it drives a fresh
agent through `wait(0)` then `wait(0.01)` and reads the rebuilt
`__past_actions__` tab. Observed after the fix: error result types
`['error','context']` with the line
`HARNESS: {"error": "duration must be a positive number"}` present in the tab;
the positive wait still produces `['result','context']` and a
`finished_waiting` row only. No assertions were added (agent.md Testing rule 1).

Verified via `python3 tests/sim_observe.py` (exit 0, session complete) and
`python3 -m pytest tests/test_apps_file_search.py -q` (3 passed, no new failures).
(leave empty; builder fills in what it did + commit)
