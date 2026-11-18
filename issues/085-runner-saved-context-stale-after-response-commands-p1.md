# [P1] Runner persists agent context only pre-LLM, leaving saved context stale after response commands

- Status: done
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

Fixed in `core/agent/runner.py` (core-local, as the Suggested fix requires —
the stale snapshot is produced by `AgentRunner.run`, so no app-shaped fix is
possible; no dept-owned app dirs touched).

- Extracted `_build_agent_context(agent_id, agent, max_pa)` as the single
  canonical `get_agent_context` call with the full agent flag set. Both the
  pre-LLM save (#082) and the new post-command refresh use it, so the two
  snapshots cannot drift in format (point 3).
- After `_handle_commands_in_order` and the final past-action record/trim, the
  runner now rebuilds and persists `save_agent_context(agent_id, final_ctx)`,
  recomputing `max_past_actions` from the (possibly config-updated) agent so
  the saved snapshot reflects the end-of-turn tab world (points 1, 3).
- Alarm-notification prepend stays a prompt-path decoration: it is not added
  inside `_build_agent_context`, and the already-sent prompt is never altered.
  It IS re-applied to the post-turn saved copy so the #082 guarantee (saved
  context carries the banner the agent saw) is preserved — reconciling the
  apparent tension between #082 and #085 point 2 (point 2).
- Optional short-circuit (point 4): `_handle_commands_in_order` resets and
  sets `self._last_commands_mutated` when a command is consumed; the extra
  rebuild/save is skipped only when no command mutated state and there is no
  past-actions service (i.e. nothing could have changed). With a past-actions
  service, the assistant row/trim itself changes `__past_actions__`, so the
  refresh always runs — correctness over a misleading no-op skip.
- Verification (observe, don't assert): added a #085 block to
  `tests/sim_observe.py` and ran `python3 tests/sim_observe.py` (exit 0).
  Observed: marker in pre-LLM prompt = False, in saved context BEFORE run =
  False, AFTER run = True with line `[tab 5] [Note: I085_MARKER_TAB] ...`.
  #082 (banner in saved context = True) and #083 (failed/completed run rows)
  observations unchanged. `python3 -m py_compile core/agent/runner.py` OK.
- Commit: `fix: #085 refresh saved agent context after response commands`.
