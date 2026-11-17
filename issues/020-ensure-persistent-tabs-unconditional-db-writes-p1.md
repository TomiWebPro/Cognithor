# [P1] `ensure_persistent_tabs` performs unconditional per-turn DB writes for `__past_actions__`

- Status: done
- Area: waste
- Found: 2026-11-16 by cognithor-audit (run #current)
- App/core paths: `core/app/app_manager.py:340-410` (`ensure_persistent_tabs`), called from `core/app/app_manager.py:get_agent_context` on every context rebuild

## Problem
When a persistent `__past_actions__` tab already exists, `ensure_persistent_tabs` always marks it dirty even if nothing changed:

```python
if app_id == "__past_actions__":
    if new_params.get("max_past_actions") != max_past_actions:
        new_params["max_past_actions"] = max_past_actions
        needs_update = True
    new_params["agent_can_change_max_past_actions"] = agent_can_change_max_past_actions
    needs_update = True
```

`agent_can_change_max_past_actions` is overwritten and `needs_update` is set to `True` unconditionally. Because `get_agent_context()` runs every turn (and calls `ensure_persistent_tabs`), this causes an `UPDATE agent_open_apps ...` write on every context render for the common case where params are already correct. This is unnecessary DB churn and work in the hottest path.

## Why it matters (vision link)
`VISION.md`: "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." and favors lean/fast operation. Unnecessary per-turn writes add latency and contention without changing what the agent sees.

## Suggested fix
Compare-before-write: only assign `agent_can_change_max_past_actions` and set `needs_update = True` when the stored value differs from the desired value (same pattern already used for `max_past_actions` and `agent_id` checks). Audit sibling branches in the same loop for similar unconditional mutations and apply the same guard where safe. Keep behavior identical; this is a pure no-op-avoidance optimization observable as fewer writes per turn in a traced/simulated run.

## Builder notes
- Fixed by compare-before-write on the `__past_actions__` branch of `ensure_persistent_tabs` (`core/app/app_manager.py`): `agent_can_change_max_past_actions` is now assigned and `needs_update` set only when the stored value differs, matching the sibling (`max_past_actions`, `agent_id`) branches. Removed the unconditional overwrite + `needs_update = True`. Added a short comment referencing #020.
- Sibling branches were audited already use the compare-before-write pattern; no other unconditional mutation existed in the loop, so no further change was needed.
- Core change was unavoidable: the bug lives in `core/app/app_manager.py` (shared tab-management code owned by the fix loop), not in any dept-owned app dir. No app-shaped fix exists because no app handler is involved. Behavior is otherwise identical (pure no-op-avoidance).
- Verified via `python3 tests/sim_observe.py` (full session, exit 0): all manifests parse, all apps execute, repeated context rebuilds fine, `__past_actions__` tab + past actions render correctly, #101 protocol-loop checks pass — READ output, no drift.
- Targeted observation (standalone trace, no repo file changes): over 5 steady-state context rebuilds the `ensure_persistent_tabs` `__past_actions__` UPDATE count went from 9 (old buggy behavior, simulated) to 0 (fixed) — the redundant per-turn write is eliminated.
- Commit: `fix: #020 skip unconditional __past_actions__ param write in ensure_persistent_tabs`
