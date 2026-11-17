# [P2] Runner re-serializes verbose duplicate `agent_info` JSON into every LLM prompt

- Status: open
- Area: waste
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17)
- App/core paths:
  - `core/agent/runner.py:94-105` (builds `agent_info` with `indent=2`, prepends to every prompt)
  - `core/past_action/past_actions.py:165-168` + `core/past_action/handler.py:33-37` (already render `max_past_actions` / `agent_can_change_max_past_actions`)
  - `core/context_window/handler.py:27` (already renders `context_window`)

## Problem
Every `run()` turn rebuilds an 11-line pretty-printed JSON session block and prepends it to the prompt:

```python
agent_info = json.dumps({
    "type": "session",
    "agent": {"name": agent.name, "agent_id": agent.agent_id,
              "context_window": agent.context_window,
              "max_past_actions": agent.max_past_actions or 15,
              "agent_can_change_max_past_actions": agent.agent_can_change_max_past_actions},
}, indent=2)
context_text = agent_info + ("\n\n" + ctx if ctx else "")
```

`context_window`, `max_past_actions`, and `agent_can_change_max_past_actions` are already rendered every turn by the persistent `__context_window__` and `__past_actions__` tabs, so they are paid twice. Only `name`/`agent_id` are unique to this block. Unlike #043/#045 (tab help text) and #017 (context-window count), this targets the harness-injected session banner.

## Why it matters (vision link)
VISION.md:24-25 "every wasted token … is paid on EVERY turn. Bloat is the enemy"; VISION.md:33 "Waste: … duplicate context."

## Suggested fix
In `core/agent/runner.py`, drop the fields already tab-rendered and emit the identity as a single compact line (e.g. `f"agent={agent.name} id={agent.agent_id}"`) with no `indent=2`. Observe via `python main.py -s` that the banner is shorter while identity remains visible. This is a small core de-bloat (not new capability), so per extension-only rule it must be routed to the gate/fix dept rather than an app builder; no app-shaped equivalent exists.

## Builder notes
