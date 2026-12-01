# [P2] Falsy stored `max_past_actions` (e.g. `0`) resolves to 15 in the runner but clamps to 3 in the simulator

- Status: done
- Area: drift
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `core/agent/runner.py:137` — `max_pa = clamp_max_past_actions(agent.max_past_actions or 15)` (first context build)
  - `core/agent/runner.py:196` — identical expression, recomputed after an in-turn `config max_past_actions` command (issue #170 fix)
  - `core/agent/runner.py:70-80` — `_build_agent_context(..., max_past_actions=max_pa)` feeds `get_agent_context()` at `:139`/`:224` and `PastActionsService.trim_actions()` at `:212`
  - `sim_agent_service/simulator.py:230-234` — `_context_kwargs_from_agent()`: `flag()` is plain `getattr(agent, name, default)`, so an explicit falsy stored value survives; `"max_past_actions": clamp_max_past_actions(flag("max_past_actions", 15))` is consumed at `:416` by `_dispatch._ctx` (and the plain-input path)
  - `sim_agent_service/simulator.py:1189` — `simulation_main` passes the stored value straight to `clamp_max_past_actions()`
  - `core/agent/command_input.py:277-278,295-306` — `MIN_PAST_ACTIONS = 3`, `MAX_PAST_ACTIONS_CAP = 200`; the clamp's docstring (`:296-301`) says it exists to clamp "values already stored on an agent (e.g. by an older run or an admin path)"
  - `core/agent/runner.py:82-87` — the #205 fix resolves `context_window` on explicit `None` only; the same explicit-`None` pattern was never applied to `max_past_actions`
  - `api_service/routers/agents_router.py:215-221,249-256` and `agents_service/database.py:117-118,157-158` enforce `max_past_actions >= 3` on write today, so the drift is reachable only from a legacy/corrupt stored row — hence P2 rather than P0

## Problem

The two dispatch paths resolve a stored falsy `max_past_actions` differently before handing it to the **same** clamp helper:

```python
# core/agent/runner.py:137 (and :196)
max_pa = clamp_max_past_actions(agent.max_past_actions or 15)
# `or 15` substitutes 15 for ANY falsy stored value: 0, "", False, [].

# sim_agent_service/simulator.py:234
"max_past_actions": clamp_max_past_actions(flag("max_past_actions", 15)),
# flag() = getattr(agent, name, default): an explicit 0 stays 0.

# sim_agent_service/simulator.py:1189
max_pa = clamp_max_past_actions(agent.max_past_actions if hasattr(agent, "max_past_actions") else 15)
```

For an agent row with `max_past_actions = 0`, production computes
`clamp(15) = 15` while the simulator computes `clamp(0) = 3`
(`core/agent/command_input.py:306`: `max(MIN_PAST_ACTIONS, min(number, MAX_PAST_ACTIONS_CAP))`).
That resolved number is re-paid on **every** rebuilt turn: it sizes the
`__past_actions__` context window (`runner.py:80`, `:139`, `:224`) and the
per-turn trim (`runner.py:212`), so the human rehearsing the agent sees up to
15 rows where production shows 3 — and the trim keeps different row counts in
the two stores. The `or 15` short-circuits the very defense-in-depth the clamp
helper documents for stored legacy/admin values.

This is the exact mirror of the already-fixed #205 (`context_window=0` resolved
to 4096 in the runner but stayed 0 in the simulator, commit `201da74`). That fix
switched `context_window` to explicit-`None` resolution at `runner.py:86-87` and
left the sibling `max_past_actions` call sites with the old falsy-default pattern.
Not a duplicate of #205 (different field, #205 is `done`), #170 (a mid-turn stale
local `max_pa`, `done`), #058 (command range validation, `done`), or any open
issue — no open issue names `max_past_actions=0`, falsy stored values, or the
`or 15` pattern.

## Why it matters (vision link)

`VISION.md:32` names drift between the simulator and production `AgentRunner`
as a first-class audit lens, and `agent.md:38-42` (Testing rule 3) makes the
simulator the contract: "`_dispatch` must always accept exactly what production
`AgentRunner` accepts … Any drift breaks a human's ability to step into the
agent's shoes — treat that as a P0 bug." A rehearsal that renders a different
history window than production violates `VISION.md:22-23` ("a human must always
be able to step into the agent's shoes"). P2 here only because current REST/DB
writes already enforce `>= 3`, limiting reachability to legacy or directly
stored rows; the defect is in the shared dispatch contract itself, not in an
app (`VISION.md:12-15`, frozen core), so there is no app-shaped fix.

## Suggested fix

1. In `core/agent/command_input.py`, next to `clamp_max_past_actions`, add a
   single resolver `resolve_max_past_actions(value, default=15)` that
   substitutes `default` **only** when `value is None` and otherwise delegates
   to `clamp_max_past_actions` — the explicit-`None` rule #205 established for
   `context_window`.
2. Call it from `core/agent/runner.py:137` and `:196`, and from
   `sim_agent_service/simulator.py:234` and `:1189`, so a stored `0`, `""` or
   `False` clamps identically (to 3) on both paths. Keep `MIN_PAST_ACTIONS = 3`
   and `MAX_PAST_ACTIONS_CAP = 200` as the single source of truth.
3. Observe, don't assert (`agent.md:29-37`): with a local stored row holding
   `max_past_actions = 0`, run one turn in the simulator and one through the
   runner path and read the rebuilt `__past_actions__` tab in both — the row
   count and the rendered window must match. No new pytest assertion matrix.

## Builder notes
Batch-M2 (9964643, merged 860cbea): fix + regression test (tests/test_batch_m2_fixes.py, 22 pass); touched suites 74 + parity 46 pass, sim_observe green.
