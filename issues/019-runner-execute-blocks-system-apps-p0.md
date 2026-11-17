# [P0] Production `AgentRunner` execute path blocks `__system__` apps (simulator allows them)

- Status: done
- Area: drift
- Found: 2026-11-16 by cognithor-audit (run #current)
- App/core paths: `core/agent/runner.py:480-505` (`_do_execute`), `sim_agent_service/simulator.py:456-472` (execute dispatch)

## Problem
`AgentRunner._do_execute` enforces `agent_app_mgr` installation/enabled checks for every `app_id` and returns early if no record is found or app is disabled:

```python
if self.agent_app_mgr is not None:
    record = self.agent_app_mgr.get_agent_app(agent_id, app_id)
    if record is None or not record.is_enabled:
        logger.warning("Agent %s tried to execute uninstalled/disabled app '%s'", agent_id, app_id)
        return
```

It does **not** exempt system handlers (e.g. `__list_apps__`, `__notes__`, `__diary__`, `__time__`, etc.), which are registered in `AppTabManager._handlers` but are not installed via `AgentAppManager`. The simulator explicitly skips this gate for system apps:

```python
if agent_app_mgr is not None and not app_id.startswith("__"):
    record = agent_app_mgr.get_agent_app(agent_id, app_id)
    ...
```

As a result, an `{"command":"execute","app_id":"__..."} ` block parsed from an agent response is silently ignored in production but can be accepted by the simulator path, creating command-handling drift and breaking parity for any future/system-tool execution flows.

## Why it matters (vision link)
`VISION.md` and `agent.md` require: "The simulator is the contract. `sim_agent_service/simulator.py` `_dispatch` must always accept exactly what production `AgentRunner` accepts..." and flags drift as a top audit concern. A human stepping into the agent's shoes via the simulator cannot rely on behavior that diverges in production.

## Suggested fix
In `core/agent/runner.py:_do_execute`, mirror the simulator gate: only consult `agent_app_mgr` for non-system app IDs (e.g. `if self.agent_app_mgr is not None and not app_id.startswith("__"):`). Keep existing enabled/config injection behavior for user apps. Add/adjust the essential simulator-vs-runner protocol smoke to cover `execute` on a system handler path if applicable (or at minimum a manual-observation check) so this parity cannot regress.

## Builder notes
- Mirrored simulator gate in `core/agent/runner.py:_do_execute`: `agent_app_mgr` install/enable/config injection now applies only when `not app_id.startswith("__")`, allowing registered system handlers to execute in production like sim while preserving user-app enforcement.
- Observed: `python3 tests/sim_observe.py` completed successfully (full scripted human-simulation session). Targeted parity observe via temp services + `AgentRunner`: `runner._handle_app_commands('{"command":"execute","app_id":"__list_apps__","action":{}}', agent)` returned `''` and recorded past-action payload with `success` for `__list_apps__` (previously silently blocked), matching simulator system-app execute allowance.
- No queue item taken (open P0 issue existed). No app created/changed, so no `python main.py -s` app open/execute/context drive required. No commit created in this run.
