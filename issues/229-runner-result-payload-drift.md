# [P1] Runner `command_results` still drift from simulator result payloads (open/close errors, execute `app_id`)

- Status: open
- Area: drift
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `core/agent/runner.py:669-683` (`visible_results.append` for execute/open/close)
  - `core/agent/runner.py:861-869` (open `ValueError` -> `None`), `:873-881` (close without `tab_id` -> `None`), `:894-902` (close not found -> `None`), `:903-911` (close `ValueError` -> `None`)
  - `sim_agent_service/simulator.py:247-249,259-260` (`_handle_open` error dicts), `:265-266,272,274` (`_handle_close` error dicts)
  - `sim_agent_service/simulator.py:500-518` (truthy result -> `{"type":"result"}` + context refresh)
  - `sim_agent_service/simulator.py:617,625` (execute result carries a top-level `app_id`)

## Problem

Issue #180 wired `visible_results` in `AgentRunner` to mirror the simulator's
`{"type":"result"}` payloads, but its builder note classified open/close
failures as `{"type":"error"}` branches and made the runner return `None` for
them. That classification is wrong: the simulator's handlers return a *truthy*
`{"error": ...}` dict, which the dispatch loop emits as a normal result:

```python
# sim_agent_service/simulator.py:247-249,500-503
if app is None and not (app_id and app_id.startswith("__")):
    return {"error": f"App '{app_id}' not found"}
...
result = _handle_open(item, services, agent_id)
if result:
    results.append({"type": "result", "command": "open", "data": result})
    results.append({"type": "context", "content": _ctx()})
```

The runner discards the identical failures:

```python
# core/agent/runner.py:861-869,674-678
except ValueError as e:
    ...
    return None            # -> no visible_results.append -> no command_results
...
result_data = self._do_open_app(cmd_obj, agent_id)
if result_data is not None:
    visible_results.append({"command": "open", "data": result_data})
```

Observed side by side on the same turn:

```
{"command":"open","app_id":"no_such_app"}
  SIM: [{"type":"result","command":"open",
         "data":{"error":"App 'no_such_app' not found"}}, {"type":"context",...}]
  RUN: response="", command_results=[]          # failure reason never surfaces

{"command":"close","tab_id":"nope"}
  SIM: [{"type":"result","command":"close",
         "data":{"error":"Tab 'nope' not found"}}, {"type":"context",...}]
  RUN: command_results=[]
```

Both paths do record an assistant past action, so this is specifically the
**in-turn result channel** a human/API observer reads. A second residual from
the same #180 plumbing: the simulator's execute result includes a top-level
`app_id` (`simulator.py:617,625`), while the runner appends only
`{"command": "execute", "data": result_data}` (`runner.py:669-672`), so a
production observer cannot attribute an execute result to its app from
`command_results` alone.

## Why it matters (vision link)

`agent.md` Testing rule 3 (lines 38-42) makes the simulator the contract:
`_dispatch` must accept exactly what `AgentRunner` accepts, and drift is a P0-
class bug. `VISION.md:32` names simulator/production divergence directly;
`VISION.md:22-23` requires a human to see what the agent sees. Here the same
rejected command produces an observable error in rehearsal and silence in
production, so the rehearsal is not faithful.

## Why not a duplicate

#180 is done and its own builder note is the source of the wrong
`{"type":"error"}` classification. #178 concerns `summary=` on *stored* past
actions, #040/#021 concern whether a past action exists at all, #207 concerns a
null/non-string `app_id` crash, and #063/#074 concern diary-only result
surfacing. None of the 41 currently open issues covers the in-turn result
shape of open/close failures or the execute `app_id` wrapper key.

## Suggested fix

Core-local parity plumbing (no app-dir changes), one session:

1. In `core/agent/runner.py`, have `_do_open_app` / `_do_close_tab` return the
   bounded `{"error": ...}` dict on their failure branches instead of `None`,
   so the existing `visible_results.append` sites emit a result matching the
   simulator's `data`. Keep the past-action recording unchanged.
2. Add the top-level `app_id` to the runner's execute result payload to match
   `simulator.py:617,625` (use `cmd_obj`'s `app_id`).
3. Prefer defining these result payloads once in `core/agent/command_input.py`
   and consuming them in both paths, as #180 did for note results, so a future
   addition cannot re-diverge silently.
4. Verify by observation in `python -m cli_service.server -s` and a production
   trace: `open` an unknown app, `close` a missing tab, and execute an app —
   `command_results` / `results` must be byte-shape identical in both paths.
   Run `tests/test_core_command_set_parity.py` and `tests/sim_observe.py`.

## Builder notes

