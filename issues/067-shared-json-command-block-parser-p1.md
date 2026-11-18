# [P1] Duplicated JSON command-block parser risks runner/simulator protocol drift

- Status: done
- Area: drift
- Found: 2026-11-17 by cognithor-audit (run #current)
- App/core paths:
  - `core/agent/runner.py:648-675` (`AgentRunner._parse_json_block` static method)
  - `core/agent/runner.py:198,404,452,567,683` (all runner command parsing call sites)
  - `sim_agent_service/simulator.py:295-319` (`_parse_json_block` module function)
  - `sim_agent_service/simulator.py:338` (embedded command extraction uses simulator parser)
  - `agent.md:40-44` (simulator is the contract; runner/simulator must accept the same commands)

## Problem
Brace-delimited command JSON parsing is implemented twice with near-identical state machines:

```python
# core/agent/runner.py:648
@staticmethod
def _parse_json_block(text: str, start: int) -> tuple[dict, int]:
    depth = 0; in_string = False; escape = False; i = start
    ...  # scan braces/strings, json.loads(block), return (obj, end)
    raise ValueError("Unmatched opening brace")

# sim_agent_service/simulator.py:295
def _parse_json_block(text: str, start: int) -> tuple[dict, int]:
    depth = 0; in_string = False; escape = False; i = start
    ...  # same logic
    raise ValueError("Unmatched opening brace")
```

Any future fix to escaping, brace handling, or error behavior must be applied in both places. If they diverge, the same agent output can be parsed/consumed differently in production (`AgentRunner`) vs the human-observable simulator, breaking command extraction parity.

## Why it matters (vision link)
`VISION.md` and `agent.md` require the simulator to be the contract and for simulator vs production command acceptance to stay identical; brace-parsed text commands are the harness protocol. Parser drift is a direct path to unobservable or inconsistent agent behavior ("treat that as a P0 bug" class concern). Consolidation also reduces duplicated core logic (leverage).

## Suggested fix
One-session, behavior-preserving refactor (app-shaped where possible, minimal core touch if needed):
1. Extract the JSON-block scanner into a single shared helper (e.g. `core/agent/command_parse.py` or a small internal utility module importable by both paths) with the current semantics and signature (`(text, start) -> (dict, end)`).
2. Update `core/agent/runner.py` and `sim_agent_service/simulator.py` to use the shared helper; remove the duplicated implementations.
3. Keep parsing/command behavior unchanged; verify manually via `python main.py -s` that embedded/multiple commands, escaped quotes, and malformed blocks behave as before and match runner expectations.

## Builder notes
- Extracted the duplicated brace/string JSON-block scanner into a single shared
  `parse_json_block(text, start, *, fix_keys=False)` in `core/agent/command_input.py`
  (the existing shared simulator<->runner command-input module). It keeps the
  exact `(text, start) -> (dict, end)` signature and `ValueError("Unmatched
  opening brace")` error.
- `AgentRunner._parse_json_block` and the simulator module-level
  `_parse_json_block` are now thin one-line delegates to that shared helper;
  the two near-identical state machines are gone (scanner sentinel now appears
  in exactly one source file).
- Behavior preserved via an explicit `fix_keys` flag: the runner still quotes
  bare keys before `json.loads` (`fix_keys=True`), the simulator still feeds the
  raw block (`fix_keys=False`). This is a core touch but unavoidable — the
  duplication lives in `core/agent/runner.py` + `sim_agent_service/simulator.py`,
  neither is a dept-owned app dir nor `apps/_lib/`; no app-shaped location can be
  imported by both paths. No app/manifest interface changed.
- Verified by comparing the new helper against both original implementations
  across 8 edge-case inputs (nested blocks, `}` inside strings, escaped quotes,
  bare keys, unmatched brace) — all outputs identical.
- Added a focused #067 observation block to `tests/sim_observe.py`. Verified by
  READING the full `python3 tests/sim_observe.py` output (exit 0, whole session
  completes, no regression):
```
### #067 shared scanner module=.../core/agent/command_input.py runner_delegates=True sim_delegates=True
### #067 embedded scan: blocks=2 labels=['I67-A', 'I67-B'] note_with_brace_and_quote='a } and "q"'
### #067 malformed block -> ValueError (no crash)
### #067 both-path embedded multipart: simulator=['I67Sim1', 'I67Sim2'] runner=['I67Run1', 'I67Run2']
```
Both dispatch paths parse embedded/multiple commands identically; a `}` and
escaped quotes inside a quoted value are handled; a malformed block fails
cleanly without crashing. Commit: `fix: #067 single-source JSON command-block parser for runner+simulator`.
