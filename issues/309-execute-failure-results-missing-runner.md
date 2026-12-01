# [P1] Runner emits no in-turn result for failed `execute` (uninstalled app / missing handler) while the simulator emits one

- Status: done
- Area: drift
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `core/agent/runner.py:669-673` — the only `visible_results.append` for `execute`; gated on `result_data is not None`
  - `core/agent/runner.py:735-746` — `_do_execute`: app not installed/enabled → records a past action, returns `None`
  - `core/agent/runner.py:754-764` — `_do_execute`: no registered handler → records a past action, returns `None`
  - `sim_agent_service/simulator.py:577-589` — not installed → `{"type":"error","data":err,"app_id":...}` + a fresh context
  - `sim_agent_service/simulator.py:597-606` — no handler → `{"type":"error","data":err,"app_id":...}` + a fresh context
  - `core/agent/runner.py:253-258` — `command_results` is the production in-turn channel the observer reads

## Problem

Both paths now persist the same failure as an assistant past action (that half was fixed by #040/#178), but only the simulator surfaces it in the in-turn result channel:

```python
# sim_agent_service/simulator.py:577-589 (not installed)
err = {"error": f"App '{app_id}' is not installed or not enabled for this agent"}
results.append({"type": "error", "data": err, "app_id": app_id})
...
results.append({"type": "context", "content": _ctx()})
continue
```

```python
# core/agent/runner.py:735-746
err = {"error": f"App '{app_id}' is not installed or not enabled for this agent"}
self.past_actions_svc.record_action(...)   # durable history only
return None
...
# :669-673
result_data = self._do_execute(cmd_obj, agent_id)
if result_data is not None:
    visible_results.append({"command": "execute", "data": result_data})
```

Observed on the same turn:

```
{"command":"execute","app_id":"no_such_app","action":{}}
  SIM: {"type":"error","data":{"error":"App 'no_such_app' is not installed or not enabled for this agent"},"app_id":"no_such_app"} + context
  RUN: command_results=[]   # failure reason never appears in the in-turn channel

{"command":"execute","app_id":"registry_only_app","action":{}}
  SIM: {"type":"error","data":{"error":"No handler registered for app: registry_only_app"},"app_id":...} + context
  RUN: command_results=[]
```

The handler-exception branch (`:766-799`) and successful execute *do* return a payload; only these two guard branches are dropped.

## Why it matters (vision link)

`agent.md:38-42` (Testing rule 3) makes the simulator the contract — `_dispatch` must accept and surface exactly what `AgentRunner` does, and drift is P0-class. `VISION.md:32` names simulator/production divergence directly; `VISION.md:22-23` requires a human to step into the agent's shoes. Rehearsing a failed execute teaches a visible error + refreshed context; production gives the observer silence until the error is re-rendered (if at all) on a later turn from `__past_actions__`.

## Why not a duplicate

- #040 (done) fixed **whether a past action is recorded** for these branches; #178 (done) fixed the `summary=` label that hid the error text in `__past_actions__`. Neither touches `command_results`.
- #229 (open) is scoped to **open/close** error result payloads and the top-level `app_id` wrapper on a successful execute; its suggested fix step 2 adds `app_id` only. It does not name the two `_do_execute` failure branches above.
- #195 (done) covers a rejected command's raw block leaking into the response, not the failure result payload.

## Suggested fix

Core-local, one session (same unavoidable-core exception as #229; no app-dir changes):

1. Have `_do_execute` return the bounded `{"error": ...}` dict on the not-installed (`:735-746`) and no-handler (`:754-764`) branches instead of `None`, preserving the existing past-action recording and logging. The existing `visible_results.append` then emits a payload matching the simulator's `data`.
2. Define both error payloads once in `core/agent/command_input.py` and consume them in runner and simulator, as #180 did for note results, so they cannot re-diverge.
3. Confirm the payload stays bounded (`app_id` and a fixed error string only — no model echo).
4. Verify by observation, not assertions: drive both failing executes through `simulation_main` and a production `AgentRunner.run()` trace; compare the error result shape and the rebuilt `__past_actions__` text. Run `tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M2 (9964643, merged 860cbea): fix + regression test (tests/test_batch_m2_fixes.py, 22 pass); touched suites 74 + parity 46 pass, sim_observe green.

