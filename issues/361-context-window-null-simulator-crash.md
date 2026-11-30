# [P0] `context_window=None` crashes the simulator while production defaults to 4096

- Status: done
- Area: drift
- Found: 2026-11-25 by cognithor-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `agents_service/database.py:105-128` — `create_agent(context_window=None)` accepts and stores a NULL cap
  - `sim_agent_service/simulator.py:222-241` — `_context_kwargs_from_agent()` uses `getattr`, preserving an explicit `None`
  - `sim_agent_service/simulator.py:1189-1207` — simulator startup independently reads the raw `agent.context_window` and passes it into context construction
  - `core/agent/runner.py:78-93` — production resolves only an explicit `None` to the 4096 default
  - `core/context_window/handler.py:14-28` — evaluates `None > 0`, raising before the usage line can render
  - `core/app/app_manager.py:1185-1194,1242-1246` — renders and persists the resolved `max_tokens` value
  - `tests/test_core_parity_context_window_none_smoke.py:96-115` — the existing non-strict xfail pins this exact divergence

## Problem

The service layer permits a NULL context-window cap, and the two dispatch paths resolve it differently:

```python
# core/agent/runner.py:86-87
context_window=(agent.context_window
                if agent.context_window is not None else 4096)

# sim_agent_service/simulator.py:230-236
def flag(name, default):
    return getattr(agent, name, default) if agent is not None else default
...
"context_window": flag("context_window", 4096),  # explicit None survives
```

With `show_context_window=True`, the simulator passes `max_tokens=None` into
`ContextWindowHandler.generate_interface()`, where `None > 0` raises `TypeError`.
The startup path repeats the raw read at `simulator.py:1191`, so selecting such an
agent can abort before the REPL even starts.

Observed against real temporary services:

```text
create_agent(context_window=None, show_context_window=True)
stored cap = None
SIM context -> escaped TypeError: '>' not supported between instances of 'NoneType' and 'int'
RUN context -> Tokens: 266 / 4,096
RUN stored __context_window__.params.max_tokens = 4096
```

The production agent sees a working default budget; the human rehearsal cannot
build or observe that agent's world.

## Why it matters (vision link)

`agent.md:38-42` makes the simulator the contract and explicitly classifies
simulator/runner acceptance or behavior drift as P0. `VISION.md:22-23` requires a
human to be able to step into the agent's shoes, while `VISION.md:32` names
simulator-versus-`AgentRunner` drift as a first-class audit lens. Here the same
agent record aborts rehearsal but runs normally in production, and the persisted
context-window budget differs as well.

## Suggested fix

Core/harness contract fix; no app-local change can resolve the agent record before
context construction.

1. Define one shared resolver that maps only `None` to `4096` and preserves an
   explicit `0` and positive integer caps.
2. Use it in `AgentRunner._build_agent_context`,
   `simulator._context_kwargs_from_agent()`, and the startup flag collection at
   `simulator.py:1189-1195`.
3. Observe agents with caps `None`, `0`, `300`, and `4096` through both paths. Each
   pair must build successfully and persist the same `max_tokens`; the existing
   NULL-cap xfail should become an observed passing smoke.
4. Run `python3 tests/sim_observe.py` and read the full output to confirm ordinary
   context construction remains unchanged.

Non-duplication: done #205 fixed the opposite `0`-versus-`4096` resolution case and
added the runner's explicit-None rule, but left both simulator reads preserving
`None`. Open #257 concerns model-poisoned `__context_window__` tab params that
crash both paths; it does not resolve a NULL agent field or the stored-budget
drift. Open #267 is redundant context-window rendering, and open #350 is the
systemic xfail-baseline problem, not this concrete divergence.

## Builder notes

Added the single resolver `resolve_context_window(value)` to
`core/agent/command_input.py`: it maps only `None` to 4096 and preserves `0`
and positive caps (#205 unchanged). It is now used by:
- `AgentRunner._build_agent_context` (replacing the inline conditional),
- `simulator._context_kwargs_from_agent` (replacing the raw `getattr` result),
- the simulator startup flag collection
  (`cw = resolve_context_window(getattr(agent, "context_window", 4096))`).

Evidence: agents created with caps `None`, `0`, `300` and `4096` and
`show_context_window=True` build successfully on both paths and persist the
same `__context_window__.params.max_tokens` (`None` -> 4096, others unchanged);
the simulator no longer raises `TypeError: '>' not supported ... 'NoneType'`.
The existing NULL-cap xfail in
`tests/test_core_parity_context_window_none_smoke.py` is now a strict passing
test (marker removed).

Regression test: `tests/test_core_context_window_null_cap_parity_fix.py`
(resolver unit + 4 parity caps + startup flag read; `pytest -q` 15 passed with
the updated baseline/smoke).
Commit: `fix: 361 share one context_window None resolver` (this commit;
`git log --grep 'fix: 361'`).