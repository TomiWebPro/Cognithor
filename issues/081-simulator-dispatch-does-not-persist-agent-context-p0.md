# [P0] Simulator command dispatch does not persist updated agent context

- Status: done
- Area: drift
- Found: 2026-11-17 by cognithor-audit (run #manual)
- App/core paths: `sim_agent_service/simulator.py:143-169`, `sim_agent_service/simulator.py:375-386`, `sim_agent_service/simulator.py:390-468,521-555,595,618,644,669,702,715,733,755,773`; production comparison `core/agent/runner.py:77-89`

## Problem
`_context()` saves rebuilt context via `agent_mgr.save_agent_context(...)` only when an `agent_mgr` argument is provided, but simulator dispatch builds contexts through `_ctx()` without passing `agent_mgr`. As a result, command-driven state changes during dispatch emit refreshed context to the human/UI but do not persist the updated context snapshot the way production does each run.

```python
# sim_agent_service/simulator.py
def _context(..., agent_mgr=None) -> str:
    ctx = app_tab_mgr.get_agent_context(...)
    if agent_mgr:
        agent_mgr.save_agent_context(agent_id, ctx)
    return ctx

def _dispatch(...):
    def _ctx() -> str:
        return _context(
            agent_id, services["app_tab_mgr"],
            ...,
            notes_manager=notes_manager,
        )
    services["app_tab_mgr"].advance_turn(agent_id, notes_manager=notes_manager)
    ...
    results.append({"type": "context", "content": _ctx()})  # repeated in command paths
```

Production persists the built context before LLM execution (`core/agent/runner.py:77-89`), so persisted/saved context state can diverge between simulator-driven sessions and production runs even when tab state mutations are similar.

## Why it matters (vision link)
Violates VISION/agent.md: "Every app human-drivable through the simulator..." and "The simulator is the contract... Any drift breaks a human's ability to step into the agent's shoes — treat that as a P0 bug." If the simulator does not persist context snapshots consistently, humans cannot reliably observe the same saved context/state artifacts the runtime relies on.

## Suggested fix
- Pass `agent_mgr=services.get("agent_mgr")` from `_ctx()`/dispatch context-building paths (and any direct `_context` calls in dispatch flows that should mirror runtime persistence semantics).
- Decide and document a single persistence rule: persist after turn advance and after state-changing command completions (or at equivalent checkpoints) so saved context matches what is shown/emitted.
- Keep behavior observable and minimal; avoid adding nonessential snapshots beyond what is needed for parity with production state.

## Builder notes
- Fixed in `sim_agent_service/simulator.py`: the `_ctx()` closure inside
  `_dispatch` now passes `agent_mgr=services.get("agent_mgr")` into `_context`,
  so every context emitted during dispatch is persisted via
  `agent_mgr.save_agent_context(...)`. This mirrors production
  `AgentRunner.run` (core/agent/runner.py:76-89), which advances the turn then
  saves the built context; the two other `_context` call sites (`_handle_input`
  and the simulator session header) already passed `agent_mgr`, so dispatch was
  the sole gap.
- Persistence rule documented inline at the fix: every context emitted during
  dispatch (post-turn-advance, after state-changing commands, and in the
  context-emitting error paths) is persisted so the saved snapshot matches what
  the human/agent was just shown. Added no extra nonessential snapshots beyond
  the existing emission checkpoints (`_context` already no-ops when
  `agent_mgr` is absent, so `services.get(...)` is safe).
- No core edits; purely the simulator dispatch path, per the "simulator is the
  contract" rule. No queue item taken — an open P0 issue existed (#081 was the
  oldest open P0: Found 2026-11-17 07:01, vs #088 at 08:45).
- Observed via `python3 tests/sim_observe.py`: full scripted human-simulation
  session (manifest checks, open/execute flows, tabs, close, garbage/unknown
  handling) completed successfully.
- Observed via the real simulator entry point `python3 api_service/main.py -s`
  (no root `main.py` exists in this refactored tree; `-s` routes through
  `cli_service.server` → `simulation_main`). Drove agent `lqgKXP` with open →
  execute (`sqlite_query`, `SELECT count(*) FROM agents` → row `2`) → context
  and read each emitted panel as the agent would.
- Direct parity check on a temp DB (`tests/app_check.make_services`):
  `agent_mgr.get_agent(id).last_context` was `None` before dispatch; after a
  `write_diary` command it exactly equals the emitted context string and
  contains the diary text — confirming saved state now tracks emitted state.
- Note: `tests/test_apps_file_search.py` has a pre-existing failure asserting
  `"alpha.py"` appears in the `open` interface ("Not executed yet"), which my
  one-line change cannot affect (open never calls `_ctx()`); it is the exact
  wording-rot pytest case agent.md warns about and is out of scope here.
- No commit created in this run.
