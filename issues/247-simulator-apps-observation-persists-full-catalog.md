# [P2] Simulator `apps` / `tabs` observations persist full payloads into one past-action row

- Status: done
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit
- App/core paths:
  - `sim_agent_service/simulator.py:540-551` (`tabs` branch: `json.dumps({"tabs": data})`)
  - `sim_agent_service/simulator.py:552-562` (`apps` branch: `json.dumps({"apps": data})` with `name` / `description` / `icon` per app)
  - `sim_agent_service/simulator.py:421-430` (`_record_observation()` compact-ack helper)
  - `sim_agent_service/simulator.py:526-539` (`context` branch already uses that helper — the correct pattern)
  - `core/past_action/past_actions.py:101-113` (`get_recent_actions`: `SELECT * … LIMIT 15`, full `content` materialized on every rebuild)
  - `core/past_action/past_actions.py:184-204` (renderer shows only ~100 chars per row)
  - `apps/_lib/output.py:40-72` (`compact_for_past_action()` exists; used for execute results at `simulator.py:650-651`, not here)

## Problem

The `apps` and `tabs` observation commands write their **entire result** into a single assistant past-action row, unlike the `context` command which was fixed in #087 to record only a compact acknowledgement.

```python
# sim_agent_service/simulator.py:552-562
data = [{"app_id": ..., "name": ..., "description": ..., "icon": ...} for a in apps]
results.append({"type": "result", "command": "apps", "data": data})
if past_actions_svc:
    past_actions_svc.record_action(agent_id, "assistant", json.dumps({"apps": data}), time_svc=time_svc)
```

Measured with 74 installed apps: one `{"command":"apps"}` writes a **31,344-character** row. After 15 such observations, the rolling 15-row window holds **250,885 characters** of `content`, of which the rebuilt `__past_actions__` tab renders only ~1,500 characters (100/row). Every context rebuild therefore fetches and builds ~250 KB of strings that are immediately discarded, and the entire history window becomes identical catalog fragments — real actions are evicted and become invisible to the agent. The `tabs` branch has the same uncompact pattern (smaller per row, but unbounded in open-tab count).

## Why it matters (vision link)

VISION.md:24-25: "every wasted token in `generate_interface()` is paid on EVERY turn. Bloat is the enemy." `agent.md`:24 defines past actions as a **rolling** history tier, not a mirror of the app catalog. VISION.md:22-23 requires the human rehearsal in the simulator to remain faithful — the full payload is already returned as the observation result, so duplicating it into every later rebuilt context adds no observability, only cost and eviction of meaningful actions.

## Suggested fix

Simulator-only change (no core edit):

1. In `simulator.py:552-562`, replace the `json.dumps({"apps": data})` record with `_record_observation({"command": "apps", "count": len(data), "compact": True})` (same shape as the `context` branch at :526-539). Keep the complete `data` in the returned `{"type": "result"}` payload so the human still observes the whole catalog.
2. Apply the same treatment to `tabs` at :540-551 (`count`, `compact: True`), again leaving the full `data` result intact.
3. Verify by observation in `python -m cli_service.server -s`: issue several `apps` / `tabs` commands followed by a real note or execute action; read the rebuilt context. The past-actions window must stay small and still show the other actions, while each observation result still lists every app/tab.

## Builder notes
Batch-G (2fd2b86, merged 7fe86bc): fix + flipped/passing baseline or new regression test; targeted 74 passed + sim_observe green.

