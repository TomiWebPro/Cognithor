# [P2] `PATCH /tabs/{tab_id}/persist` silently reshapes the agent's tab-world with no observable cause

- Status: done
- Area: vision
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `api_service/routers/apps_router.py:274-287` (`toggle_tab_persistence`)
  - `core/app/app_manager.py:1278-1290` (`set_tab_persistence` — bare DB `UPDATE`, no `record_action`)
  - `core/app/app_manager.py:575-576` (only non-persistent tabs get the `{close_tab:"..."}` affordance), `:683` (persistent tabs store interface text durably), `:730-731` (persistent tabs cannot be closed by the agent), `:978-1000,1090`
  - `grep -rn "set_tab_persistence" sim_agent_service/` returns zero — there is no simulator command for this transition
  - `grep -rn "record_action" api_service/ --include=*.py` returns zero

## Problem

An authenticated operator can flip a tab's persistence through REST:

```python
# api_service/routers/apps_router.py:284-287
persistent = payload.get("persistent", True)
app_tab_mgr.set_tab_persistence(tab_id, bool(persistent), agent_id=record.agent_id)
app_tab_mgr.refresh_interface(tab_id, agent_id=record.agent_id)
```

`set_tab_persistence` (`app_manager.py:1278-1290`) is a bare SQL `UPDATE` followed by a cache pop. The transition changes the *shape* of the agent's world: an ephemeral tab becomes permanent and unclosable (`app_manager.py:730-731`), loses its `{close_tab:"..."}` affordance (`:575-576`), and its rendered text switches from cache-only to durably persisted (`:683`). Yet no past action is recorded, there is no brace command for it, and the simulator has no `set_tab_persistence` path. A human driving `python -m cli_service.server -s` therefore sees a tab that cannot be closed or explained — no cause line in `__past_actions__` and no command they could have issued to reproduce it.

Not already filed: #320 covers REST writes into **notes/diary/alarms** and explicitly scopes itself to `notes_router`, `diary_router`, `alarms_router` — it never mentions `apps_router` or tab structure. #075/#230 concern *interface_text* persistence and a rendered tag; #027 concerns ownership scoping; #018 concerns cache invalidation. No open issue names `set_tab_persistence`, the `PATCH /tabs/{tab_id}/persist` route, or an operator flipping `is_persistent`.

## Why it matters (vision link)

`VISION.md:22-23` — "a human must always be able to step into the agent's shoes." `VISION.md:35-36` — "vision breaks: **anything a human can't observe via the simulator**" is explicitly the auditor's lens. The agent's world is rebuilt from tabs every turn (`VISION.md:4-5`); an external mutation that changes which tabs are permanent, closable and durable with no cause line and no replayable command makes the human's observed world incomplete and unreproducible.

## Suggested fix

Frozen-`api_service` exception (as used by #310/#319/#320), one session:

1. Emit one compact, bounded past-action row for the mutation via the same shared writer used by dispatch and the simulator (`app.state.past_actions_svc` exists in `api_service/main.py`), mirroring the payload shape at `core/agent/runner.py:260-272` — record only the tab id and `is_persistent` value, never the rendered interface text.
2. Add a `set_tab_persistence` command to `AgentRunner` and to `simulator._dispatch` (mirroring the `close_tab` result shape) so a human can reproduce the transition in the simulator.
3. Verify by observation: flip a tab via REST, open the simulator, read `__past_actions__` and the tab's affordances in the rebuilt context, and confirm one cause line explains the change and the same command can reproduce it. Run `tests/sim_observe.py` and `tests/test_core_command_set_parity.py` and read the full output.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.

