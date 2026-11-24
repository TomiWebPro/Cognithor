# [P2] Simulator `help` command is not recorded in past actions (drift from dispatch contract)

- Status: done
- Area: drift
- Found: 2026-11-17 by cognithor-audit
- App/core paths: `sim_agent_service/simulator.py:434-437,828-856`

## Problem
For most recognized commands in `_dispatch()`, the simulator records the user command before handling and records an assistant-side action/result (or error) into `past_actions_svc`. For `help`, it records the user command at the common pre-dispatch point, but the help branch appends the help payload without recording an assistant past action:

```python
if past_actions_svc and not embedded_mode:
    past_actions_svc.record_action(agent_id, "user", item_raw, time_svc=time_svc)
...
elif command in ("help",):
    help_data = { ... }
    results.append({"type": "help", "commands": help_data})
    # no past_actions_svc.record_action(...) for assistant/help result
```

This leaves an unpaired user action in past-actions history whenever `help` is used and makes help interactions differ from other command interactions in recorded context.

## Why it matters (vision link)
Past actions are part of the rebuilt turn context and the agent/human-observable history (VISION.md: state rebuilt every turn; simulator is the human window into agent behavior). Inconsistent recording creates avoidable drift/noise in history and makes simulated behavior harder to trust and compare.

## Suggested fix
In the `help` branch of `_dispatch()`, record a compact assistant past action (e.g. summary like `help` and minimal payload or a small marker) consistent with other non-mutating commands, before returning results. Keep the stored payload small to avoid context bloat. Manually observe a simulator session: `help` should produce paired, bounded past-action entries like other commands.

## Builder notes
Simulator-side only (`sim_agent_service/simulator.py`, no core/app changes).
The `help` branch already paired the user command with an assistant past
action, but persisted the entire 21-command help catalog
(`{"help": help_data}`) — replaying every usage string in `__past_actions__`
on every later turn. Replaced that payload with a compact marker
`{"command": "help", "command_count": N}`; the full catalog is still returned
in the turn's `help` result, so human-observable output is unchanged.

Verified by observation: `python3 tests/sim_observe.py` exits 0 (full output
read); `python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed; a
direct `help` dispatch showed paired past actions
`user {"command": "help"}` / `assistant {"command": "help", "command_count": 21}`.

Code commit: `ee581c3` (`fix: 084-simulator-help-command-bypasses-past-actions-recording-p2`).
