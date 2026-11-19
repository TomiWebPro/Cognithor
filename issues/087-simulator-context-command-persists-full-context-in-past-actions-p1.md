# [P1] Simulator `context` command records the full rebuilt context as a past action (self-amplifying bloat)

- Status: done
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
Fixed simulator-local, no core/app/_lib contract changes. In `sim_agent_service/simulator.py` `_dispatch()`:
- Added a nested `_record_observation(payload)` helper (next to `_ctx()`) that persists a compact JSON acknowledgement to past actions instead of a large payload.
- Replaced the `context` command branch's `record_action(..., json.dumps({"context": content}))` with `_record_observation({...})` that stores only `command`, `chars`, `lines` and a `compact: true` marker. The full rebuilt context is still returned to the caller via `results.append({"type":"context","content":content})`, so human/agent observation is unchanged.
This stops the self-amplifying bloat where the whole world was duplicated into `__past_actions__` on every `context` observation. Did not touch `apps`/`tabs`/`help` (small payloads; out of scope for this single issue).

Verification: `timeout 60 python3 tests/sim_observe.py` -> exit 0, "OBSERVE SESSION COMPLETE" (no new errors). Targeted check: two `context` observations produced past-action records `{"command": "context", "chars": 1615, "lines": 41, "compact": true}` and `{"command": "context", "chars": 1769, "lines": 43, "compact": true}` — 0 records containing the full context text (previously ~1.6-1.8KB each), while the full text was still returned to the caller.
