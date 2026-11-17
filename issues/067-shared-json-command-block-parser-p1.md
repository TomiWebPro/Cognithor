# [P1] Duplicated JSON command-block parser risks runner/simulator protocol drift

- Status: open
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
(leave empty; builder fills in what it did + commit)
