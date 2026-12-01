# [P2] Simulator `config` / `set_alarm` rejection branches emit no refreshed context, so saved state diverges from production

- Status: done
- Area: drift
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `sim_agent_service/simulator.py:698-741` (`config`): three rejection branches at `:700-706` (missing `max_past_actions`), `:713-722` (`past_actions_error` range rejection), `:723-729` (agent not allowed) append an error result + past action but **no** `_ctx()`; only the success branch at `:741` emits context
  - `sim_agent_service/simulator.py:944-953` (`set_alarm` missing time): error result + past action, no `_ctx()`; the success/error branches at `:967,977,986` do emit `_ctx()`
  - `sim_agent_service/simulator.py:442-453` (`_ctx()`): now passes `agent_mgr` into `_context`, so every emitted context is also persisted as saved state (#081)
  - `core/agent/runner.py:392-398,403-416,417-423` — the same three `config` rejections each call `_drop_command_block(...)`
  - `core/agent/runner.py:616-626` — `set_alarm` missing-time rejection calls `_drop_command_block(...)`
  - `core/agent/runner.py:292-303` — `_drop_command_block` sets `_last_commands_mutated = True`
  - `core/agent/runner.py:222-228` — end of turn rebuilds `final_ctx` and calls `save_agent_context(...)` whenever a command may have mutated state

## Problem

Both paths record the rejected command as an assistant past action, but only
production refreshes and persists the context afterwards. Simulator,
rejected `config` (`simulator.py:717-722`):

```python
err = error_result(range_error)
results.append({"type": "error", "data": err})
if past_actions_svc:
    past_actions_svc.record_action(
        agent_id, "assistant", json.dumps(err), time_svc=time_svc,
    )
# branch ends — no results.append({"type": "context", "content": _ctx()})
```

The `config` missing-value branch (`:700-706`) and not-allowed branch
(`:723-729`), plus `set_alarm` with no `time` (`:944-953`), have the same
shape. Production, identical input (`runner.py:408-415`, `:622-625`):

```python
self._record_command_outcome(agent_id, err)
visible_results.append({"command": "error", "data": err})
response, i = self._drop_command_block(response, brace_pos, end)  # sets _last_commands_mutated
# run():222-228 -> final_ctx = self._build_agent_context(...); save_agent_context(...)
```

Because `_ctx()` passes `agent_mgr=services.get("agent_mgr")`
(`simulator.py:450`), a human rehearsing a rejected `config` or `set_alarm`
sees no refreshed context panel and `agent_mgr.get_agent(id).last_context`
stays at its pre-command snapshot — the new rejection row is absent until
some later command happens to call `_ctx()`. In production the saved
snapshot always includes that row. A human therefore cannot step into the
agent's shoes for the rejection turn.

Verified not-duplicate: #044 (done) added `_ctx()` only to the two `wait`
branches and says nothing about `config`/`set_alarm`; #081 (done) fixed
persistence *at existing `_ctx()` call sites* and did not add missing ones;
#155 (done) added only the missing `set_alarm` past-action record and its
builder note explicitly says "no other branch changed"; #275 (open) is the
inverse direction (runner handler-exception path missing context refresh);
#329 (open) is about a redundant save, not a missing one.

## Why it matters (vision link)

VISION.md:32 — "Drift: simulator vs production `AgentRunner` accepting
different things". agent.md:38-42 makes this binding: the simulator
`_dispatch` must accept exactly what production accepts, and "any drift
breaks a human's ability to step into the agent's shoes — treat that as a
P0 bug." VISION.md:22-23 requires every app to be human-drivable through the
simulator. The gap here is narrowly scoped to rejection branches, so P2, but
it is the same contract violation.

## Suggested fix

In `sim_agent_service/simulator.py`, append
`results.append({"type": "context", "content": _ctx()})` after the error
result in each `config` rejection branch (`:700-706`, `:713-722`,
`:723-729`) and in the `set_alarm` missing-time branch (`:944-953`),
mirroring the `config` success branch at `:741` and the #044 `wait` fix. No
frozen-core edit: `_ctx()` already persists via `agent_mgr`, so this also
brings `last_context` in line with `runner.py:222-228`.

Verify by observation (not assertion): script `_dispatch` with an invalid
`config` (`{"command":"config","max_past_actions":999}`) and with
`{"command":"set_alarm"}`; read the emitted `context` result and
`agent_mgr.get_agent(id).last_context` and confirm the rejection row is now
present immediately, with no wording snapshots.

## Builder notes
Batch-D (ba76b81/31af3cf, merged 2a99367): parity fix + flipped baseline or new batch-d regression test; 194+45 targeted green, sim_observe green.
