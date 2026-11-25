# [P0] `context_window=0` resolves to 4096 in AgentRunner but stays 0 in the simulator

- Status: done
- Area: drift
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `core/agent/runner.py:69` — `context_window=agent.context_window or 4096,` (falsy `0` becomes the default)
  - `sim_agent_service/simulator.py:223` — `"context_window": flag("context_window", 4096),` where `flag` is `getattr` (`:217-218`), so an explicit `0` is preserved; same resolution at `:1114` in `simulation_main`
  - `core/app/app_manager.py:1084` and `:1149`, `:1204` — the resolved value is written into the `__context_window__` tab as `max_tokens`
  - `api_service/routers/agents_router.py:210-214` and `:243-248` — the API accepts any integer, including `0` (no minimum validation), so the state is reachable
  - `tests/test_core_parity_context_zero_smoke.py` — non-strict xfail documenting this exact divergence; no issue number on it

## Problem
The two paths resolve the same agent's context-window cap differently:

```python
# core/agent/runner.py:69
context_window = agent.context_window or 4096        # 0 -> 4096

# sim_agent_service/simulator.py:217-223
def flag(name, default):
    return getattr(agent, name, default) if agent is not None else default
...
"context_window": flag("context_window", 4096),      # 0 -> 0
```

For an agent with `context_window=0` and `show_context_window=True`, production writes `max_tokens = 4096` into the `__context_window__` tab while the simulator writes `max_tokens = 0`. A human rehearsing that agent sees a different context budget than the production agent does. The stored budget is the observable state, not wording, so this is a real tab-world divergence.

## Why it matters (vision link)
agent.md "Testing rules" #3 (binding): "The simulator is the contract. `sim_agent_service/simulator.py` `_dispatch` must always accept exactly what production `AgentRunner` accepts... Any drift breaks a human's ability to step into the agent's shoes — treat that as a P0 bug." VISION.md:22-23 — every app must be human-drivable through the simulator. This is a window-build divergence on reachable, API-accepted state.

## Suggested fix
Make both paths resolve the cap with the same explicit-none rule: replace `agent.context_window or 4096` in `core/agent/runner.py:69` with `agent.context_window if agent.context_window is not None else 4096` (or share one normalizer used by runner, `_dispatch`, and `simulation_main`). Keep non-zero behavior byte-for-byte identical. The fix must touch the runner/simulator harness rather than an app — both are the contract itself, not app code. Proof: drive an agent with `context_window=0` through both paths and confirm the stored `__context_window__` `max_tokens` matches; the xfail in `tests/test_core_parity_context_zero_smoke.py` should flip to XPASS.

## Builder notes
Fixed newest-first (build/test). In `core/agent/runner.py`
`AgentRunner._build_agent_context`, replaced `agent.context_window or 4096`
with an explicit-None resolution (`agent.context_window if ... is not None
else 4096`). An explicit cap of `0` is now preserved by the production path,
matching the simulator's `getattr(agent, "context_window", 4096)` / `hasattr`
resolution, so both write the same `max_tokens` into `__context_window__`.
Non-zero caps are byte-for-byte unchanged; callers pass `context_window` to
`get_agent_context` as before.

Observed (not asserted wording): drove agents with cap `0`, `300`, `4096`
through both `_dispatch` and the runner's `_build_agent_context` and read the
stored tab budget — `0/0`, `300/300`, `4096/4096`. The previously-xfail
`tests/test_core_parity_context_zero_smoke.py::test_zero_cap_stored_budget_same`
now XPASSes (2 passed, 1 xpassed). `python3 tests/sim_observe.py` exits 0;
`pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q`
= 22 passed (no new failures). One commit:
`fix: #205 resolve context_window=0 identically in runner and simulator`.
