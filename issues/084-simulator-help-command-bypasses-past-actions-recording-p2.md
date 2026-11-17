# [P2] Simulator `help` command is not recorded in past actions (drift from dispatch contract)

- Status: open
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
(leave empty; builder fills in what it did + commit)
