# [P2] Simulator JSON-array batch rebuilds and persists the full context once per emitted command

- Status: done
- Area: waste
- Found: 2026-11-29 by cognithor-audit (issue-finder, run #issue-finder-2026-11-29)
- App/core paths:
  - `sim_agent_service/simulator.py:442-453` — `_ctx()` closure passes `agent_mgr` into `_context()` on every call
  - `sim_agent_service/simulator.py:217-218` — `_context()` writes a whole-blob `save_agent_context(agent_id, ctx)` on every invocation
  - `sim_agent_service/simulator.py:496` — `for item in items:` loop processes a JSON-array batch one command at a time
  - `sim_agent_service/simulator.py:489,555,564,566,627,645,669,697,741,772,809,850,886,898,910,929,967,977,986,1014,1036,1079` — 22 `_ctx()` call sites, nearly all inside the batch loop
  - `agents_service/database.py:193-198` — `save_agent_context` is `UPDATE agents SET last_context = ?, last_context_updated_at = ?` (full string, no delta)
  - `core/agent/runner.py:148-149,222-228` — production saves only at turn boundaries (pre-LLM and end-of-turn), never per command

## Problem

The simulator intentionally emits a refreshed context panel after each command so a
human can observe the world step by step. But `_ctx()` also **persists** that context
each time:

```python
# sim_agent_service/simulator.py:442-453
def _ctx() -> str:
    return _context(
        agent_id, services["app_tab_mgr"],
        notes_manager=notes_manager,
        agent_mgr=services.get("agent_mgr"),   # <- enables the save at :218
        alarm_notification=alarm_notification,
        **_context_kwargs_from_agent(agent),
    )
```

For a submitted JSON-array batch of N commands, the loop at `:496` therefore performs
up to N full `get_agent_context()` builds (each with its own tab scan, interface
refresh, note/diary/past-action live reads and CW fixed-point joins) and N ~24 KB
`last_context` blob writes. All but the last snapshot are immediately overwritten and
never observed by any consumer — the final one is the end-of-turn world. A 10-command
batch pays ~10 full context builds and ~240 KB of redundant DB writes in one human
rehearsal.

This is not open #329: that issue is about the *runner's* two per-turn saves and
explicitly cites the simulator as "writes once and is the reference shape". That
premise is false for batches. #081 (done) introduced the per-emission persistence;
#087 and #247 target full-context payloads in past actions; #420 targets duplication
within one returned payload. None covers N saves per submitted batch.

## Why it matters (vision link)

VISION.md:25 — "every wasted token in `generate_interface()` is paid on EVERY turn.
Bloat is the enemy." VISION.md:22-23 — the simulator must let a human step into the
agent's shoes; the per-command panels that enable that are worth keeping, but the
per-command *database persistence* is invisible to the human and buys nothing.
agent.md Testing rule 3 makes the simulator the contract, so its persistence shape
should match production's turn boundary rather than multiply work by batch length.

## Suggested fix

1. Keep emitting one context panel per command (observation semantics unchanged,
   including the single collected alarm banner from `:440`).
2. Stop passing `agent_mgr` from `_ctx()` (`:450`) so intermediate `_context()` calls
   build and return the panel without writing `agents.last_context`.
3. After the batch loop finishes, call the shared `_context()` **once** with
   `agent_mgr=services.get("agent_mgr")` (and the same alarm notification / resolved
   flags) to persist the final world, covering both the structured-batch and
   embedded-command exits. Preserve the rejection/early-return branches so they still
   save exactly once (open #480's "saved state must match emitted state" invariant).
4. Verify with `python -m cli_service.server -s`: submit a 3-command batch, check each
   panel is shown and that `agents.last_context` is written once with the final world.

## Builder notes
Batch-D (ba76b81/31af3cf, merged 2a99367): parity fix + flipped baseline or new batch-d regression test; 194+45 targeted green, sim_observe green.

