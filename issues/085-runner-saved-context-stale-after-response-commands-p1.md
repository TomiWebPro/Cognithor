# [P1] Runner persists agent context only pre-LLM, leaving saved context stale after response commands

- Status: open
- Area: drift
- Found: 2026-11-17 by cognithor-audit (run #current)
- App/core paths:
  - `core/agent/runner.py:76-89` (advance/build/save context before chat)
  - `core/agent/runner.py:122-145,169-172` (chat, execute response commands, record past action, return without re-saving context)
  - `sim_agent_service/simulator.py:167-170,346-370` (`_context` can persist via `save_agent_context`; dispatch rebuilds context around operations for observability)

## Problem
`AgentRunner.run()` rebuilds and persists the agent's context snapshot before calling the model, but never refreshes/persists it after handling the model's response commands:

```python
# core/agent/runner.py
self.app_tab_mgr.advance_turn(agent_id, notes_manager=self.notes_manager)
ctx = self.app_tab_mgr.get_agent_context(...)
if self.agent_mgr:
    self.agent_mgr.save_agent_context(agent_id, ctx)
...
response, usage = self.endpoint_mgr.chat(...)
response, wait_seconds = self._handle_commands_in_order(response, agent, agent_id)
...
if self.past_actions_svc is not None:
    self.past_actions_svc.record_action(agent_id, "assistant", response, ...)
...
return {"response": response, ...}
```

`_handle_commands_in_order` can mutate visible state (open/close/update tabs, execute apps, create/edit/delete notes, write diary, set/ack alarms, config). None of those mutations trigger a post-turn `save_agent_context`, so the DB-stored context (used for inspection/observability and external consumers) reflects pre-action state rather than the end-of-turn world.

## Why it matters (vision link)
VISION.md emphasizes that "an agent's whole world is its open tabs; every turn the world is rebuilt..." and that behavior must remain observable. `agent.md` binds testing/operation to what humans and agents can observe. Stale persisted context is a drift in observability: what is saved diverges from the actual tab state produced by the turn, making debugging, simulator-parity checks, and state inspection misleading.

## Suggested fix
Concrete, core-local one-session fix (parity/observability plumbing; no app changes):
1. After `_handle_commands_in_order` completes and before returning (and after any final past-action recording/trim needed for an accurate snapshot), rebuild the agent context via `self.app_tab_mgr.get_agent_context(...)` with the same agent flags and persist it with `self.agent_mgr.save_agent_context(agent_id, ctx)`.
2. Keep alarm-notification prepend semantics limited to the LLM prompt path (do not retroactively alter the already-sent prompt); the saved snapshot should represent current tab/world state.
3. Ensure context-window token accounting/tab refresh behavior remains consistent with existing rebuild semantics (reuse the same helper path; avoid introducing a second divergent context format).
4. (Inventive optimization nobody asked for) short-circuit the post-command save when no state-mutating command was consumed in the turn (e.g. track a `mutated` flag in command handling) to avoid an extra full context rebuild+DB write on no-op responses.

## Builder notes
(leave empty; builder fills in what it did + commit)
