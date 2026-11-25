# [P0] Simulator trusts a stale cached agent after external updates or deletion

- Status: open
- Area: drift
- Found: 2026-11-25 by cognithor-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `sim_agent_service/simulator.py:415-417` — context flags and config permission are resolved from the caller's cached `agent` before any fresh lookup
  - `sim_agent_service/simulator.py:424-435` — reloads `turn_agent` only for the paused check, then falls back to the stale object when the agent no longer exists
  - `sim_agent_service/simulator.py:442-453` — every rebuilt context still resolves flags from the stale `agent`
  - `sim_agent_service/simulator.py:528-543,723-734` — plain-input context and `config` authorization also use the stale record
  - `sim_agent_service/simulator.py:1161-1177,1232` — the REPL selects one `AgentRecord` and reuses it for the whole session
  - `core/agent/runner.py:122-139` — production reloads the agent every run and refuses a missing or paused agent before advancing time or building context
  - `agents_service/database.py:142-191` — external updates and deletion change the authoritative row independently of the simulator's cached object

## Problem

The simulator caches the selected `AgentRecord` at startup. `_dispatch()` does
perform a fresh lookup at `simulator.py:425`, but uses it only to re-check
`status`; if the lookup returns `None`, line 427 silently restores the stale
object. All visibility flags were already resolved at lines 415-417, and
`_ctx()` resolves them again from the original object at line 452. The
`config` branch likewise authorizes changes with the cached
`agent_can_change_max_past_actions` value.

Observed against real temporary services:

```text
External update show_diary=True -> False:
  persisted show_diary = False
  SIM context: [Diary] present, DIARY-SENTINEL present
  RUN prompt:  [Diary] absent,  DIARY-SENTINEL absent

External revocation agent_can_change_max_past_actions=True -> False:
  SIM config: {"status":"updated","max_past_actions":10}; stored=10
  RUN config: {"error":"Agent not allowed to change max_past_actions"}; stored=15

Delete the selected agent while retaining its cached object:
  SIM create_note succeeded; 1 ghost note and 7 ghost tabs created
  RUN raised ValueError: Agent not found: <id>
```

A long-running rehearsal can therefore expose memory the operator hid, honor a
revoked permission, and mutate state for an agent production refuses to run.

## Why it matters (vision link)

`agent.md:38-42` makes the simulator the contract and classifies any
simulator/`AgentRunner` behavior drift as P0. `VISION.md:22-23` requires a human
to step into the agent's shoes, and `VISION.md:32` names this drift as a
first-class audit lens. Here the simulator shows a different world, accepts a
different command, and creates ghost state for a deleted agent.

## Suggested fix

Core/harness contract fix; no app-local change can refresh the selected agent.

1. At the start of `_dispatch()`, resolve one authoritative record from
   `agent_mgr`. When a manager is present and the record is missing, return a
   bounded `Agent not found` error before alarm collection, `advance_turn`,
   context persistence, past-action writes, or command dispatch. Do not fall
   back to the cached object; retain the fallback only for manager-less legacy
   callers.
2. Use that fresh record for `_context_kwargs_from_agent`, `_handle_input`,
   `_ctx`, `max_pa`, and the `config` permission check. Apply an in-turn config
   update to the fresh local record.
3. Refresh the REPL's selected record (or rely entirely on `_dispatch`'s fresh
   resolution), including the initial context render.
4. Observe external changes to `show_diary`, `show_notes`, `context_window`,
   config permission, and status while a session remains open, then delete the
   selected agent. Context, command acceptance, and stored state must match
   production; deletion must create zero notes, tabs, or past actions.
5. Run `python3 tests/sim_observe.py` and read the full output.

Non-duplication: done #225 added the paused-turn gate but did not replace the
stale record used for flags or fail closed on deletion. Open #361 concerns
`context_window=None` resolution, #170 concerns the local `max_pa` refresh after
an in-turn config command, and #277 concerns past-action roles. Open
#332/#334/#335 concern REST mutations being unobservable; none addresses the
simulator's cached record or deleted-agent fallback. #214 concerns API
authorization, which remains a separate boundary.

## Builder notes
