# [P2] Runner re-serializes verbose duplicate `agent_info` JSON into every LLM prompt

- Status: done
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
Fixed on `build/test` (commit subject `fix: agent-info-json-per-turn-duplicate-context`). Replaced the 11-line `json.dumps(..., indent=2)` session banner in `core/agent/runner.py::run()` with a single compact line `agent=<name> id=<agent_id>`. Dropped `context_window`, `max_past_actions` and `agent_can_change_max_past_actions` because they are already rendered every turn by the persistent `__context_window__` / `__past_actions__` tabs — the duplicate tokens were paid twice. Agent identity remains visible on the first prompt line; no protocol/command shape changed, so simulator/runner command parity is untouched (the simulator's JSON block is a human-facing display panel, not the model prompt). `json` import retained (still used by past-action recording). No shared helper needed and no `apps/_lib/`, `core/` API, README, BATCH-QUEUE or queue edits. Verified: `python3 tests/sim_observe.py` exit 0; `python3 -m pytest tests/test_apps_file_search.py -q` = 3 passed (no new failures).
