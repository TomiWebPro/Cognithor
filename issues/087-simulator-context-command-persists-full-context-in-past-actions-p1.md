# [P1] Simulator `context` command records the full rebuilt context as a past action (self-amplifying bloat)

- Status: open
- Area: waste
- Found: 2026-11-17 by cognithor-audit (run #current)
- App/core paths:
  - `sim_agent_service/simulator.py:487-497` (`context` command in `_dispatch`)
  - `sim_agent_service/simulator.py:346-370` (`_ctx()` rebuilds full context via `app_tab_mgr.get_agent_context(...)`)
  - Related observation helpers: `sim_agent_service/simulator.py:506-516` (`apps` records full catalog), `498-505` (`tabs`), `832-861` (`help`)

## Problem
When a human/agent requests the `context` command in the simulator, dispatch rebuilds the full agent context and then stores that entire text again inside past actions:

```python
elif command in ("context",):
    content = _ctx()
    results.append({"type": "context", "content": content})
    if past_actions_svc:
        past_actions_svc.record_action(
            agent_id, "assistant", json.dumps({"context": content}), time_svc=time_svc,
        )
```

`_ctx()` returns the complete rebuilt world (all open/persistent tab interfaces). Recording it as a past-action payload duplicates that whole state into history, which is itself included in subsequent rebuilt contexts. Repeated `context` observations therefore multiply bloat across turns instead of being a cheap inspection.

## Why it matters (vision link)
VISION.md: "Lean and fast: context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." `agent.md` Testing rules make the simulator the contract for human-observable behavior; observation commands must not poison the very context they help inspect. Persisting full-context snapshots as actions makes long simulator sessions noisy, slow, and less truthful to normal operation.

## Suggested fix
App-shaped/simulator-local one-session fix (no core/app contract changes required):
1. Stop recording the full `content` blob for the `context` command in past actions. Record a compact acknowledgement/summary instead (e.g. command name, char/token count or tab count, and optionally a hash/marker) so history reflects that an observation occurred without duplicating the world.
2. Keep the on-screen/returned `{"type":"context","content": ...}` result unchanged so humans still observe the full context when they ask for it.
3. (Inventive optimization nobody asked for) apply the same "observe without duplicating payload" policy to other high-volume inspection commands where appropriate (e.g. `apps` catalog, `help`) by storing summaries in past actions while still returning full data to the caller, gated behind a small helper to keep behavior consistent.
4. Verify via a short simulated session (`python main.py -s` / scripted dispatch) that issuing `context` no longer inflates subsequent `__past_actions__` entries with the full context text.

## Builder notes
(leave empty; builder fills in what it did + commit)
