# [P1] Simulator strips leading `/` from command names; runner does not

- Status: open
- Area: drift
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17)
- App/core paths:
  - `core/agent/runner.py:210` — `command = normalize_command(str(cmd_obj.get("command", "")).lower())` (no `.lstrip("/")`); recognized set at `:185-191`
  - `sim_agent_service/simulator.py:402-403` — `command = item.get("command", "").lower().lstrip("/")` **then** `normalize_command(command)`
  - `core/agent/command_input.py:75-77` — `normalize_command` only maps `open_app`/`close_tab`

## Problem

The structured-input path of the simulator normalizes away a leading slash on the `command` field; the runner does not:

```
input command "/wait"
  runner:    normalize_command("/wait".lower())              -> "/wait"  (not recognized)
  simulator: normalize_command("/wait".lower().lstrip("/"))  -> "wait"   (executed)
```

So `{"command":"/wait","duration":5}` drives a real wait + past-action in the simulator, but in production the JSON block is left verbatim in the response text and no wait occurs. Same for `/execute`, `/config`, `/set_alarm`, etc. This is a distinct normalization from the three in #101 (`fix_json_keys`, `normalize_item`, `normalize_command`); `.lstrip("/")` was never moved into the shared helper.

## Why it matters (vision link)

`agent.md:39-43` — "`_dispatch` must always accept exactly what production `AgentRunner` accepts … treat that as a P0 bug"; VISION.md:32 "Drift: simulator vs production `AgentRunner` accepting different things." A human can drive slash-prefixed commands in the simulator that do nothing in production, breaking step-in observability.

## Suggested fix

Unify in the shared helper: move `.lstrip("/")` into `core/agent/command_input.py::normalize_command` so both `simulator.py:402-403` and `runner.py:210` inherit it, then drop the simulator-local `.lstrip("/")`. Add a `{"command":"/wait",...}` probe to the protocol-loop step in `tests/sim_observe.py` and confirm both paths execute it.

## Builder notes

