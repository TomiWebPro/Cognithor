# [P2] `max_interactions` is int-coerced by the runner but passed raw by the simulator (note commands)

- Status: done
- Area: drift
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `sim_agent_service/simulator.py:584-585` (`create_note`), `:632`, `:642` (`reset_note_lifetime`) — raw `max_int`
  - `core/agent/runner.py:256-260` (`create_note`), `:286-294` (`reset_note_lifetime`) — `int(max_int)` with fallback
  - `core/notes/notes_handler.py:129` (`max_int = int(row["max_interactions"] or 10)`) — later crash site

## Problem
The two command paths disagree on coercion of the optional `max_interactions` value:

```python
# simulator.py:584-585
max_int = item.get("max_interactions", 10)
note_id = notes_manager.create_note(agent_id, ..., max_interactions=max_int)  # raw
```
```python
# runner.py:256-260
max_int = cmd_obj.get("max_interactions", 10)
try:
    max_int = int(max_int)
except (TypeError, ValueError):
    max_int = 10
```
`reset_note_lifetime` differs likewise (simulator passes raw at `:642`; runner coerces and skips on failure at `:286-294`). For a non-integer value (e.g. `"bogus"`, or a JSON list/dict) the runner safely coerces/skips, while the simulator binds the raw value into the SQLite `INTEGER` column. A non-numeric string is stored as text and detonates on the next context rebuild at `core/notes/notes_handler.py:129` (`int(row["max_interactions"])` → `ValueError`); a list/dict crashes the SQLite parameter bind inside `_dispatch`. A numeric string works on both via SQLite affinity, so only malformed input exposes the divergence — exactly the rehearsal-path crash the simulator contract must catch.

This is NOT #118 (which names `title`/`content`/diary payload str coercion) and NOT #112 (missing-param default). It concerns `max_interactions` coercion specifically.

## Why it matters (vision link)
agent.md Testing rules #3: "The simulator is the contract. `_dispatch` must always accept exactly what production `AgentRunner` accepts … Any drift breaks a human's ability to step into the agent's shoes — treat that as a P0 bug."

## Suggested fix
In the simulator, apply the same `int()` coercion with fallback as the runner for both `create_note` and `reset_note_lifetime` (skip/match runner semantics on invalid values), so malformed `max_interactions` is consumed identically on both paths. Observe one smoke in `python main.py -s`: malformed values no longer crash dispatch or the following context rebuild.

## Builder notes

Fixed in `sim_agent_service/simulator.py` (no core edits, `apps/_lib/` untouched):
- `create_note`: `max_interactions` now goes through `int()` with a fallback to
  10 on `TypeError`/`ValueError`, exactly matching `AgentRunner`.
- `reset_note_lifetime`: same `int()` coercion with invalid values mapped to
  `None`, which hits the existing no-op guard instead of reaching the SQLite
  bind / notes handler — matching the runner's skip-on-invalid behavior.

Observed (simulator, observe-only): `create_note` with `"bogus"`, `["x"]`,
`{"x":1}`, `"7"` and `null` all returned clean created results; a following
context rebuild succeeded (no `ValueError`), and `reset_note_lifetime` no-op'd
for malformed values while `"8"` still extended the note. `python3
tests/sim_observe.py` exited 0 and `python3 -m pytest tests/test_apps_file_search.py
-q` reported 3 passed. Committed on `build/test` as `fix: 137-max-interactions-coercion-drift`.
